"""Read explicit role sections without borrowing requirements from neighbouring jobs or syllabi."""
import hashlib
import re
import unicodedata

from collectors.banks import normalized, public_url
from .evidence_text import employment_passages, governing_regime, workplace_locations
from .ingestion_storage import identity
from .ingestion_role_tables import vacancy_rows
from .ingestion_table_continuation import continuation_rows


def extract_role_facts(document, reference, states, municipalities=(), previous_page=None, include_unconfirmed=False):
    """Read cited IT roles, optionally retaining other explicit role titles for publication scope."""
    if (not isinstance(document, dict) or not public_url(document.get('url'))
            or not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(document.get('pages'), list) or not 1 <= len(document['pages']) <= 8
            or not isinstance(reference, dict) or not isinstance(reference.get('role_terms'), list)
            or not isinstance(reference.get('policy'), dict)
            or not isinstance(reference.get('policy', {}).get('generic_role_families'), list)
            or not isinstance(states, list) or type(include_unconfirmed) is not bool):
        raise ValueError('Invalid role extraction input')
    if any(not isinstance(value, str) or not value.strip() or len(value) > 500
           for value in reference['role_terms'] + reference['policy']['generic_role_families']):
        raise ValueError('Invalid role extraction terms')
    generic = {normalized(value) for value in reference['policy']['generic_role_families']}
    terms = [normalized(value) for value in reference['role_terms'] if normalized(value) not in generic]
    if not terms or any(not isinstance(value, dict) or not isinstance(value.get('code'), str)
                        or not isinstance(value.get('name'), str) for value in states):
        raise ValueError('Invalid role extraction vocabulary')
    pattern = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(value) for value in terms) + r')(?!\w)')
    if not isinstance(municipalities, (list, tuple)) or any(not isinstance(city, dict)
            or not isinstance(city.get('name'), str) or not isinstance(city.get('state'), str) for city in municipalities):
        raise ValueError('Invalid municipality reference')
    municipality_index = {}
    for city in municipalities:
        name = ''.join(char for char in unicodedata.normalize('NFKD', city['name'])
                       if not unicodedata.combining(char)).casefold()
        municipality_index.setdefault(name, []).append(city['state'])
    roles = []
    for page in document['pages']:
        if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                or not isinstance(page.get('text'), str) or len(page['text']) > 200000
                or page.get('validation', {}).get('accepted') is not True):
            raise ValueError('Role facts require accepted bounded physical pages')
        roles.extend(_page_roles(document, page, pattern, states, municipality_index, include_unconfirmed))
        rows, _ = vacancy_rows(page)
        continued = continuation_rows(page, previous_page)
        for row in [*rows, *continued]:
            fields = row['fields']
            title = _title_field(fields['title']) + (' — ' + _title_field(fields['specialty']) if fields['specialty'] else '')
            confirmed = pattern.search(normalized(title)) is not None
            if confirmed or include_unconfirmed:
                facts = 'Regime ' + fields['regime'] + '\nLocal de trabalho: ' + fields['workplace']
                role = _role(document, page, title, row['passage'], states, facts, row['locator'], municipality_index)
                if not confirmed:
                    role.update(is_it=None)
                    role['evidence']['is_it'] = []
                if 'header_evidence' in row:
                    proof = {**row['header_evidence'], 'source_url': document['url'], 'sha256': document['sha256']}
                    if 'unit_key' in document:
                        proof['unit_key'] = document['unit_key']
                    for evidence in role['evidence'].values():
                        if evidence:
                            evidence.append(proof)
                roles.append(role)
        previous_page = page
    return roles


def _page_roles(document, page, pattern, states, municipalities, include_unconfirmed):
    marker = re.compile(r'(?im)^[ \t]*(?:(?P<number>\d+(?:\.\d+)+)[ \t]+)?(?:cargo|emprego(?: p[uú]blico)?)(?:[ \t]+\d+)?[ \t]*[:–—-][ \t]*(?P<title>[^\n;]{0,500})')
    matches = list(marker.finditer(page['text']))
    roles = []
    for index, match in enumerate(matches):
        if not match['title'].strip():
            continue
        start, end = match.start(), matches[index + 1].start() if index + 1 < len(matches) else len(page['text'])
        section = page['text'][start:end]
        boundary = re.search(r'(?im)^\s*(?:conte[uú]do program[aá]tico|programa de provas|bibliografia)\b', section)
        if boundary is not None:
            section = section[:boundary.start()]
        header = normalized(page['text'][:start])
        vacancy = list(re.finditer(r'\b(?:quadro de (?:cargos|vagas)|cargos e vagas|das vagas|vagas oferecidas)\b', header))
        syllabus = list(re.finditer(r'\b(?:conteudo programatico|programa de provas|questoes de exemplo|bibliografia)\b', header))
        if syllabus and (not vacancy or syllabus[-1].start() > vacancy[-1].start()):
            continue
        numbered_job = match['number'] is not None and all(re.search(pattern, section, re.I) for pattern in
            (r'\bescolaridade\b', r'\bremunera[cç][aã]o\s+inicial\b'))
        if not vacancy and not numbered_job:
            continue
        # PDF columns often flatten into one line. Requirements must never become part
        # of the job title, even when the extractor removes the column separators.
        title = _title_field(match['title'])
        specialty = re.search(r'(?im)(?:^\s*|\|\s*)(?:especialidade|[aá]rea)\s*[:–—-]\s*([^\n;]{1,500})', section)
        if specialty is not None:
            title += ' — ' + _title_field(specialty[1])
        confirmed = pattern.search(normalized(title)) is not None
        if not confirmed and not include_unconfirmed:
            continue
        role = _role(document, page, title, section, states, municipalities=municipalities)
        if not confirmed:
            role.update(is_it=None)
            role['evidence']['is_it'] = []
        roles.append(role)
    return roles


def _title_field(value):
    return re.split(r'(?i)(?:\s*\|\s*|\s+)(?:requisitos?|escolaridade|atribui[cç][oõ]es|remunera[cç][aã]o|'
                    r'especialidade|[aá]rea|sal[aá]rio|vagas|jornada|regime|local de trabalho)\s*[:–—-]',
                    value, maxsplit=1)[0].strip(' |')


def _role(document, page, title, section, states, facts=None, table_locator=None, municipalities=None):
    citation = {'source_url': document['url'], 'sha256': document['sha256'], 'page': page['page'],
        'passage': section, 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest()}
    if 'unit_key' in document:
        citation['unit_key'] = document['unit_key']
    if table_locator is not None:
        citation['table_locator'] = table_locator
    passages = [{'passage': section if facts is None else facts, 'source_url': document['url'], 'page': page['page']}]
    framework = employment_passages(document, passages, normalized)
    statutory = bool(governing_regime(framework, normalized))
    celetista = any(re.search(r'\b(?:regime celetista|regime (?:da )?clt|regid[oa]s? pela clt)\b', normalized(value['passage'])) for value in framework)
    regime = 'statutory' if statutory and not celetista else 'clt' if celetista and not statutory else None
    places = workplace_locations(passages, states, municipalities)
    block = re.search(r'(?im)^\s*bloco\s*[:–—-]\s*([\w.-]{1,100})', section)
    return {'id': 'role-' + identity({'title': normalized(title)}), 'title': title, 'is_it': True,
        'regime': regime, 'workplaces': [{'state': state, 'basis': 'explicit_role_workplace'} for state in places],
        **({'regime_conflict': True} if statutory and celetista else {}),
        'block_id': block[1] if block is not None else None,
        'evidence': {'title': [citation], 'is_it': [citation], 'regime': [citation] if statutory or celetista else [],
                     'workplaces': [citation] if places else []}}
