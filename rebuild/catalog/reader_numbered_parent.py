"""Resolve a printed concurso citation from an independently retained earlier opening."""

from datetime import date,timedelta
import re
from urllib.parse import urlsplit

from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key, validate_evidence
from rebuild.institutions.source import canonical,digest
from rebuild.listings.reader_numbered_correction import printed_contests
from rebuild.listings.reader_compound_correction import CompoundCorrection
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
    from rebuild.listings.reader_ciga_notices import MunicipalNotice

    if isinstance(notice, MunicipalNotice):
        return _ciga_materialize(notice, parent, directory)
    if urlsplit(parent['source']['url']).netloc != urlsplit(notice.source['url']).netloc:
        raise ValueError('Opening needs independent cross-publisher evidence')
    from rebuild.listings.range_http import MAX_RESPONSE
    compound = isinstance(notice, CompoundCorrection)
    raw = _body(directory,parent['source']['document_digest'],MAX_RESPONSE if compound else 3*1024*1024)
    if compound and not raw.startswith(b'%PDF-'):
        raise ValueError('Compound reference requires the retained publisher opening PDF')
    if raw.startswith(b'%PDF-'):
        from time import monotonic
        from rebuild.listings.range_content import _pdf_text
        text = '\f'.join(_pdf_text(raw,monotonic()+15))
    else:
        text = original_html_text(raw)
    if compound:
        from rebuild.listings.reader_municipal_opening import qualify
        party = notice.beneficiary
        scope = ':'.join(party[key] for key in ('level','power','jurisdiction_uf','jurisdiction_city'))
        published = date.fromisoformat(parent['published_on'])
        original = qualify(scope,party['name'],text,published,parent['source'])
        identity = parent['identity']
        if (original['lifecycle'] != 'edital_published' or original['identity'] != identity
                or original['beneficiary'] != party or identity['identifier'] != notice.opening
                or identity['signed_on'] > notice.signed.isoformat()
                or notice.parent_signed and notice.parent_signed != identity['signed_on']):
            raise ValueError('Retained opening differs from the dated compound edital reference')
    elif printed_contests(text)!={notice.opening}:
        raise ValueError('Original opening does not print the same unique concurso number')
    source = dict(notice.source,proof_id=digest(canonical([notice.source['proof_id'],parent['source'],parent['identity']])))
    act = dict(identity=dict(issuer_id=notice.beneficiary['institution_id'],kind='retificacao',
                             identifier=notice.identifier,signed_on=notice.signed.isoformat()),
               references=[parent['identity']],beneficiary=notice.beneficiary,lifecycle=None,
               published_on=notice.published.isoformat(),source=source,facts={})
    validate_evidence(act)
    return act


def _ciga_materialize(notice, parent, directory):
    expected = parent['identity']
    # A CIGA posting can have an exact number on its official listing while the PDF
    # announces opening registrations without repeating that number. The signed opening
    # revision has already required both facts together; its retained bytes must still exist.
    if (parent['lifecycle'] != 'edital_published' or expected['kind'] != 'edital'
            or expected['identifier'] != notice.opening or expected['signed_on'] > str(notice.signed)
            or expected['issuer_id'] != notice.beneficiary['institution_id'] or parent['beneficiary'] != notice.beneficiary
            or not _ciga_original(parent['source']['url']) or not _ciga_original(notice.source['url'])):
        raise ValueError('Referred publication differs from its verified issuer or opening')
    from rebuild.listings.range_http import MIB
    opening = _body(directory, parent['source']['document_digest'], 16 * MIB)
    source = dict(notice.source, proof_id=digest(canonical([notice.source['proof_id'],parent['source'],expected])))
    act = dict(identity=dict(issuer_id=expected['issuer_id'],kind=notice.kind,identifier=notice.identifier,
                             signed_on=str(notice.signed)),references=[expected],beneficiary=parent['beneficiary'],
               lifecycle=notice.lifecycle,published_on=str(notice.published),source=source,facts={})
    if notice.assess_finality:
        from rebuild.listings.reader_ciga_finality import finality_facts

        original = _body(directory, source['document_digest'], 16 * MIB)
        act['facts'] = finality_facts(parent, act, municipal_document_text(opening),
                                     municipal_document_text(original), notice.identifier)
    validate_evidence(act)
    return act


def _ciga_original(url):
    parts = urlsplit(url)
    # The verified publisher card may serve the same official PDF from CIGA's storage origin.
    if parts.scheme != 'https' or parts.query or parts.fragment:
        return False
    if parts.netloc == 'diariomunicipal.sc.gov.br':
        return bool(re.fullmatch(r'/atos/[1-9]\d*|/arquivosbd/atos/.+\.pdf', parts.path, re.I))
    return parts.netloc == 's3cache.dom.sc.gov.br' and bool(re.fullmatch(r'/atos/.+\.pdf', parts.path, re.I))


def municipal_document_text(raw):
    """Read the retained bytes using the publisher's native document format."""
    if raw.startswith(b'%PDF-'):
        from time import monotonic
        from rebuild.listings.range_content import _pdf_text
        return '\f'.join(_pdf_text(raw,monotonic()+20))
    from rebuild.listings.ciga_open_data import original_text
    return original_text(raw.decode('utf-8'))
