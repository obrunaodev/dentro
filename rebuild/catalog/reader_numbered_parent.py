"""Resolve a printed concurso citation from an independently retained earlier opening."""

from datetime import date,timedelta
from urllib.parse import urlsplit

from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key, validate_evidence
from rebuild.institutions.source import canonical,digest
from rebuild.listings.reader_numbered_correction import printed_contests
from rebuild.listings.source_dom_es import original_html_text
from rebuild.listings.range_handoff import _body


def guard(connection, issuer, identifier):
    """Serialize candidate reader openings and corrections sharing this issuer and printed number."""
    _lock(connection, 'municipal-edital:' + issuer + ':' + identifier)


def references(connection, notice):
    """Probe the binding primary key for possible signing dates in the printed opening year."""
    year = notice.opening.split('/')[1]
    day = date(int(year),1,1)
    last = min(date(int(year),12,31), notice.signed)
    issuer = notice.beneficiary['institution_id']
    keys = [act_key(dict(issuer_id=issuer,kind='edital',identifier=notice.opening,signed_on=(day+timedelta(days=i)).isoformat()))
            for i in range((last-day).days+1)]
    rows = connection.execute("""SELECT b.identity,s.snapshot FROM public.dentro_iaia_official_act_contest b
        JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(b.contest_id,b.first_revision)
        WHERE b.act_key=ANY(%s::char(64)[]) LIMIT 2""",(keys,)).fetchall()
    if not rows:
        raise ValueError('unresolved_opening_anchor')
    if len(rows) != 1:
        raise ValueError('Ambiguous municipal opening number within the same issuer and year')
    identity,snapshot = rows[0]
    matches = [act for act in snapshot['acts'] if act['identity']==identity and act['lifecycle']=='edital_published'
               and act['beneficiary']==notice.beneficiary and act['published_on']<=notice.published.isoformat()]
    if len(matches)!=1:
        raise ValueError('Stored opening has no uniquely matching issuer and date')
    return matches[0]


def materialize(notice, parent, directory):
    """Require the concurso number in the opening text as well as the independently verified correction."""
    if urlsplit(parent['source']['url']).netloc != urlsplit(notice.source['url']).netloc:
        raise ValueError('Opening needs independent cross-publisher evidence')
    raw = _body(directory,parent['source']['document_digest'],3*1024*1024)
    if raw.startswith(b'%PDF-'):
        from time import monotonic
        from rebuild.listings.range_content import _pdf_text
        text = '\n'.join(_pdf_text(raw,monotonic()+15))
    else:
        text = original_html_text(raw)
    if printed_contests(text)!={notice.opening}:
        raise ValueError('Original opening does not print the same unique concurso number')
    source = dict(notice.source,proof_id=digest(canonical([notice.source['proof_id'],parent['source'],parent['identity']])))
    act = dict(identity=dict(issuer_id=notice.beneficiary['institution_id'],kind='retificacao',
                             identifier=notice.identifier,signed_on=notice.signed.isoformat()),
               references=[parent['identity']],beneficiary=notice.beneficiary,lifecycle=None,
               published_on=notice.published.isoformat(),source=source,facts={})
    validate_evidence(act)
    return act
