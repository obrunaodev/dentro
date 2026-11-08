"""Turn validated owned passages into cited, scoped lifecycle proposals."""
import hashlib
import re

from collectors.banks import normalized, public_url
from .ingestion_lifecycle import _instant
from .lifecycle import _completed_milestones, _registration_events, _schedule_interruption


def extract_official_events(document, roles, published_at=None):
    """Parse no more than eight accepted pages; model text alone cannot establish an event."""
    if (not isinstance(document, dict) or not public_url(document.get('url'))
            or not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(document.get('pages'), list) or not 1 <= len(document['pages']) <= 8
            or not isinstance(roles, list) or len(roles) > 10000):
        raise ValueError('Invalid bounded official event input')
    if published_at is not None:
        _instant(published_at)
    events = []
    for page in document['pages']:
        if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                or not isinstance(page.get('text'), str) or page.get('validation', {}).get('accepted') is not True):
            raise ValueError('Lifecycle events require accepted physical page evidence')
        sections = [section.strip() for section in re.split(r'\n\s*\n|(?m:^\s*(?=\d+\.\d+\.))', page['text']) if section.strip()]
        scopes = [_event_scope(section, roles) for section in sections]
        proposals = [_section_events(document, section, page['page']) for section in sections]
        restricted = any(scope[0] in ('roles', 'blocks') or scope[0] != 'all' and
            (proposal or re.match(r'(?i)^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?'
                                 r'(?:cargo|especialidade|bloco)\s*[:–—-]', section))
            for section, scope, proposal in zip(sections, scopes, proposals, strict=True))
        whole_act = _whole_result_act(page['text'])
        for section, scope, candidates in zip(sections, scopes, proposals, strict=True):
            kind, subjects = scope
            if kind == 'all' and restricted and not _explicit_global(section):
                kind, subjects = 'unresolved', []
            if len(candidates) > 1 and len(subjects) > 1:
                kind, subjects = 'unresolved', []
            citation = {'source_url': document['url'], 'page': page['page'], 'passage': section,
                'sha256': document['sha256'], 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest()}
            if 'unit_key' in document:
                citation['unit_key'] = document['unit_key']
            for name, value in candidates:
                event_scope, event_subjects = kind, subjects
                if name == 'finalized' and (_whole_contest_homologation(section) or whole_act):
                    event_scope, event_subjects = 'all', []
                events.append({'type': name, 'value': value, 'scope': event_scope, 'subjects': event_subjects,
                               'published_at': published_at, 'effective_at': None, 'evidence': [citation]})
        from .ingestion_schedule_table import schedule_registration_rows
        for passage, start, end in schedule_registration_rows(page['text']):
            citation = {'source_url': document['url'], 'page': page['page'], 'passage': passage,
                'sha256': document['sha256'], 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest()}
            if 'unit_key' in document:
                citation['unit_key'] = document['unit_key']
            for name, value in (('registration_opening', start), ('registration_deadline', end)):
                events.append({'type': name, 'value': value, 'scope': 'unresolved' if restricted else 'all',
                               'subjects': [], 'published_at': published_at, 'effective_at': None, 'evidence': [citation]})
    return events


def extract_html_events(document, text, locator, published_at=None, limited_scope=False, foreign_act=False):
    """Read a pinned declared HTML range without inventing a physical PDF page."""
    if (not isinstance(document, dict) or not public_url(document.get('url'))
            or not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(text, str) or not 1 <= len(text) <= 200000
            or not isinstance(locator, dict) or locator.get('kind') != 'declared_html_text_range'
            or type(limited_scope) is not bool or type(foreign_act) is not bool
            or set(locator) != {'kind', 'selector', 'projection_sha256', 'first_char', 'last_char'}
            or not isinstance(locator['selector'], dict) or not isinstance(locator['projection_sha256'], str)
            or not re.fullmatch('[a-f0-9]{64}', locator['projection_sha256'])
            or type(locator['first_char']) is not int or type(locator['last_char']) is not int
            or locator['first_char'] < 0 or locator['last_char'] - locator['first_char'] != len(text)):
        raise ValueError('Invalid bounded HTML event evidence')
    if published_at is not None:
        _instant(published_at)
    result = []
    for section in filter(None, (part.strip() for part in text.splitlines())):
        scope, subjects = _event_scope(section, [])
        if foreign_act or scope == 'all' and limited_scope and not _explicit_global(section):
            scope = 'unresolved'
        proof = {'source_url': document['url'], 'sha256': document['sha256'], 'passage': section,
                 'text_sha256': hashlib.sha256(text.encode()).hexdigest(), 'html_locator': locator,
                 'unit_key': document.get('unit_key', 'whole')}
        result.extend({'type': name, 'value': value, 'scope': scope, 'subjects': subjects,
                       'published_at': published_at, 'effective_at': None, 'evidence': [proof]}
                      for name, value in _section_events(document, section, None))
    return result


def _section_events(document, text, page):
    passage = {'source_url': document['url'], 'page': page, 'passage': text}
    events = [(name, value) for name, value, _ in _registration_events(passage)]
    if _completed_milestones(document, [passage])['finalization']:
        events.append(('finalized', None))
    if _schedule_interruption(document, [passage]):
        events.append(('cancelled' if re.search(r'\b(?:cancela|cancelad[oa]|anula|anulad[oa]|revoga)\b', normalized(text)) else 'suspended', None))
    if _operative_reopening(text):
        events.append(('reopening', None))
    return events


def _whole_result_act(text):
    text = ' '.join(normalized(text).split())
    notices = set(re.findall(r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', text))
    if len(notices) != 1:
        return False
    if re.search(r'\b(?:apenas|somente|exclusivamente|parcial(?:mente)?|exceto|ressalvad[oa]s?|'
                 r'restrit[oa]s?|especialidades?|blocos?)\b|'
                 r'\b(?:para|referente ao|relativo ao)\s+cargo\b', text):
        return False
    return (re.search(r'\bhomologa o resultado do concurso publico de provas para o provimento de vagas '
                      r'em cargos de nivel superior\b', text) is not None
            and re.search(r'\bart\.?\s*1[.oº° ]+\s*homologar o resultado definitivo do concurso publico '
                          r'de provas para provimento de cargos de nivel superior\b', text) is not None)


def _whole_contest_homologation(text):
    text = ' '.join(normalized(text).split())
    passive = re.search(r'\bresultado final no concurso publico\b[^.;]{0,450}\bfica\s+(?:devidamente\s+)?homologado\b', text)
    if passive:
        return re.search(r'\b(?:apenas|somente|exclusivamente|parcial(?:mente)?|exceto|ressalvad[oa]s?|'
                         r'restrit[oa]s?|especialidades?|blocos?)\b|'
                         r'\b(?:para|referente ao|relativo ao)\s+cargo\b', text) is None
    match = re.search(r'\bhomologar o concurso publico de provas destinado ao provimento de vagas '
                      r'do quadro de pessoal permanente\b(?P<qualifier>[^:]{0,500}):', text)
    if match is None:
        return False
    return re.search(r'\b(?:apenas|somente|exclusivamente|restrit[oa]s?|'
                     r'exceto|ressalvad[oa]s?|parcial(?:mente)?|com exclusao|(?:para|referente) (?:o|os|a|as|ao|aos) '
                     r'(?:cargo|cargos|especialidade|especialidades|bloco|blocos))\b',
                     match['qualifier'] + ' ' + text[match.end():]) is None


def _explicit_global(text):
    return re.search(r'\b(?:todos os cargos|todas as especialidades|integralidade do concurso)\b', normalized(text)) is not None


def _event_scope(text, roles):
    # Vacancy headers describe the table, not a restriction on the following
    # registration clause. Keep actual role/block clauses outside that table.
    text = re.sub(r'(?m)^\s*\|.*\|\s*$', '', text)
    text = normalized(text)
    text = re.sub(r'\b(?:quadro de cargos(?: e vagas)?|cargos e vagas|quadro de vagas|das vagas|vagas oferecidas)\b', '', text)
    if _explicit_global(text):
        return 'all', []
    limited = re.search(r'\b(?:cargos?|especialidades?|blocos?)\b', text)
    if limited is None:
        return 'all', []
    blocks = {role['block_id'] for role in roles if isinstance(role, dict) and isinstance(role.get('block_id'), str)
              and re.search(r'\bbloco\s*(?:n[.oº° ]*)?' + re.escape(normalized(role['block_id'])) + r'\b', text)}
    if blocks:
        return 'blocks', sorted(blocks)
    matches = []
    for role in roles:
        if not isinstance(role, dict) or not isinstance(role.get('id'), str):
            raise ValueError('Invalid event role identity')
        title = role.get('title')
        if isinstance(title, str) and re.search(r'\b' + re.escape(normalized(title)) + r'\b', text):
            matches.append(role['id'])
    from .ingestion_coded_roles import coded_roles
    coded = coded_roles(text, roles)
    if re.search(r'\bcod(?:igo)?\.?\s*\d{2,6}\b', text):
        return ('roles', [role['id'] for role in coded]) if coded else ('unresolved', [])
    if matches:
        return 'roles', matches
    return 'unresolved', []


def _operative_reopening(text):
    text = normalized(text)
    if re.search(r'\b(?:podera|caso|nao|prevista|previsto|sera|serao)\b.{0,80}\breab', text):
        return False
    return re.search(r'\b(?:ficam? reabertas? (?:as )?inscricoes|reabre (?:as )?inscricoes)\b', text) is not None
