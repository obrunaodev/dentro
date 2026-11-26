"""Qualify state openings only when the publishing agency and operative act agree."""
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_municipal_opening import _DATE, _HEADING, _PERMANENT, _TEMPORARY


_DECLARATION = re.compile(r'\btorna publica (?:a abertura|a realizacao)\b.{0,150}\bconcurso publico\b')
_CHANGED = re.compile(r'\b(?:retifica\w*|homologa\w*|convoca\w*|resultado|suspens\w*|revoga\w*|'
                      r'cancel\w*|anul\w*|extrato|prorroga\w*)\b')
_REGIME = re.compile(r'\b(?:consolidacao das leis do trabalho|regime (?:da |de )?clt|regime estatutario)\b')
_SIGNATURE = re.compile(r'\bsao paulo\s*,\s*(' + _DATE + r')\s*\.')


def _issuer_subject(issuer, clause):
    # Diário formatting varies between hyphen, en dash and spaces for the same legal name.
    words = ' '.join(re.findall(r'[\w]+', issuer))
    terms = ' '.join(re.findall(r'[\w]+', clause)) + ' '
    for hit in re.finditer(r'(?<!\w)' + re.escape(words) + r'(?!\w)', terms):
        prefix = terms[:hit.start()]
        if not re.search(r'\b(?:para|pela|com|a pedido de|a pedido da|em favor da|junto a|da entidade) '
                         r'(?:(?:a|o) )?$', prefix) and re.match(
                             r'\s+(?:(?:por meio|por intermedio|vinculada|vinculado|no uso)\b|$)', terms[hit.end():]):
            return True
    return False


def _role_document(issuer, identifier, text):
    heading = normalized(text[:2500])
    return (issuer in heading and 'concurso publico' in heading and _DECLARATION.search(heading)
            and any((int(m[1]), m[2]) == identifier for m in _HEADING.finditer(heading[:650]))
            and (_PERMANENT.search(heading) or _REGIME.search(heading)))


def _date(title, text, published):
    # A title date is the act date; the Diário posting date and auth code are separate evidence.
    written = dates(title)
    for offset in range(0, len(text), 32000):
        block = normalized(text[offset:offset + 32200])
        for signature in _SIGNATURE.finditer(block):
            written.update(dates(signature[1]))
    if len(written) != 1 or next(iter(written)) > published.isoformat():
        raise ValueError('A single printed title or signature date is required')
    return written.pop()


def qualify(act, official, text, source, attachment_pages):
    """Construct an admission only for a supported original state Executive opening."""
    issuer = official['section'].strip()
    # Executive journals can also print independent bodies. Require an explicitly
    # supervised state secretariat and an operative declaration by this exact issuer.
    if not normalized(act.layers[2]).startswith('secretaria '):
        raise ValueError('State executive beneficiary affiliation requires independent proof')
    head, title = normalized(text[:3500]), normalized(act.title)
    if _CHANGED.search(title) or _CHANGED.search(head[:110]) or _TEMPORARY.search(head[:1300]):
        raise ValueError('Original is a selection or follow-up and needs its own qualification')
    wanted = {(int(m[1]), m[2]) for m in _HEADING.finditer(title + ' ' + head[:370])}
    if len(wanted) != 1 or next(iter(wanted))[0] == 0:
        raise ValueError('Original needs a unique numbered opening heading')
    identifier = wanted.pop()
    declaration = _DECLARATION.search(head)
    agency = normalized(issuer)
    if not declaration or not _issuer_subject(agency, head[max(0, declaration.start()-1800):declaration.start()]):
        raise ValueError('Official publisher does not declare this opening')
    if not (_PERMANENT.search(head) or _REGIME.search(head)
            or any(_role_document(agency, identifier, page) for page in attachment_pages())):
        raise ValueError('Employment regime lacks evidence in this opening or its exact attachments')
    signed = _date(title, text, act.day)
    if signed[:4] != identifier[1]:
        raise ValueError('Printed edital number and signature year disagree')
    territory = dict(level='state', power='executive', jurisdiction_uf='35', jurisdiction_city=None)
    org = 'institution:' + digest(canonical([territory, agency]))
    identity = dict(issuer_id=org, kind='edital', identifier=f'{identifier[0]}/{identifier[1]}', signed_on=signed)
    evidence = dict(identity=identity, references=[], beneficiary=dict(institution_id=org, name=issuer, **territory),
                    lifecycle='edital_published', published_on=act.day.isoformat(), source=source,
                    facts={'it_status': 'unresolved'})
    validate_evidence(evidence)
    return evidence
