"""Recover concurso leads from bounded, source-located diary publication blocks."""

import hashlib
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

TITLE = re.compile(r'^(?:CONCURSO\s+P[ÚU]BLICO|EDITAL\b|RETIFICA[ÇC][ÃA]O\b|PORTARIA\b|DECRETO\b|RESOLU[ÇC][ÃA]O\b|AVISO\b|A VISO\b|COMUNICADO\b|EXTRATO\b|RESULTADO\b|CONVOCA[ÇC][ÃA]O\b|TERMO\b)', re.I)


def _normalized(text):
    return ' '.join(''.join(character for character in unicodedata.normalize('NFKD', text.casefold())
                            if not unicodedata.combining(character)).split())


def _lines(pages, config):
    ignored = re.compile(config['ignore_pattern']) if config.get('ignore_pattern') else None
    return [{'page': page['page'], 'text': line.rstrip()} for page in pages for line in page['text'].splitlines()
            if line.strip() and (ignored is None or not ignored.search(line))]


def _heading(line):
    text = line.strip()
    return bool(TITLE.match(text) and (text.upper() == text or re.match(r'^(?:Edital|Portaria|Decreto|Resolução)\s+(?:[Nn][º°o.]?|\d)', text)))


def _blocks(config, pages):
    lines = _lines(pages, config)
    start, bounded = 0, False
    if config.get('end_pattern'):
        end_pattern = re.compile(config['end_pattern'])
        for index, line in enumerate(lines):
            marker = end_pattern.fullmatch(line['text'])
            if marker:
                yield lines[start:index], marker.groupdict().get('id'), bounded, True
                start, bounded = index + 1, True
        if start < len(lines):
            yield lines[start:], None, bounded, False
        return
    start_pattern = re.compile(config['start_pattern']) if config.get('start_pattern') else None
    for index, line in enumerate(lines):
        begins = bool(start_pattern.search(line['text'])) if start_pattern else _heading(line['text'])
        if begins and index > start:
            yield lines[start:index], None, start_pattern is not None, False
            start = index
    if start < len(lines):
        yield lines[start:], None, start_pattern is not None, False


def _notice_identifiers(text):
    prefix = r'(?i:\b(?:EDITAL|CONCURSO\s+P[ÚU]BLICO)\b)'
    issuer = r'(?:\s+(?i:DE\s+ABERTURA)|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ]{1,24}(?:\s*/\s*[A-ZÀ-Ý][A-Za-zÀ-ÿ]{1,24})?)?'
    number = r'\s*(?:(?i:n)\s*(?:[.º°o]\s*){0,3})?(\d{1,4})\s*/\s*(\d{4}|\d{2})\b(?!\s*/)'
    pattern = prefix + issuer + number
    found = []
    seen = set()
    for match in re.finditer(pattern, text):
        number, year = match.groups()
        identity = (int(number), year[-2:])
        if identity not in seen:
            found.append({'identifier': number + '/' + year, 'literal': match.group().strip()})
            seen.add(identity)
    return found


def _institution(text, observation):
    author = re.search(r'\b(?:A|O)\s+(?:Presidente|Diretor[ae]?|Reitor[ae]?|Superintendente)\s+d[ao]\s+([^,;]{8,260})', text, re.I)
    if author:
        return ' '.join(author.group(1).split())
    entity = re.search(r'\b(?:A\s+)?((?:Empresa|Funda[çc][ãa]o|Universidade|Instituto Federal|Tribunal)\s+(?:de|do|da|Federal|Regional)[^,;]{8,240}?)(?=,\s|\s+(?:torna[m]?|no uso|em exerc[íi]cio)\b)', text, re.I)
    if entity:
        return ' '.join(entity.group(1).split())
    for line in text.splitlines()[:12]:
        if re.match(r'^(?:Secretaria de Estado|Prefeitura Municipal de|Câmara Municipal de|Tribunal |Universidade |Instituto Federal |Fundação |Empresa |Academia de Polícia)', line.strip(), re.I):
            return line.strip()
    institution = observation.get('institution')
    if isinstance(institution, str) and not re.search(r'di[áa]rio|jornal', institution, re.I):
        return institution
    return None


def _kind(text):
    first = _normalized(text[:1600])
    title = _normalized('\n'.join(text.splitlines()[:8]))
    if re.search(r'\b(?:nomeacao|posse|desligamento|matricula|curso de formacao|convocacao)\b', title) or re.search(r'\b(?:nomeia|torna sem efeito|fica[m]? convocad[oa]s?)\b', first):
        return 'appointment_or_later_stage'
    if re.search(r'\bretifica|\baltera(?:cao)?\b', first):
        return 'amendment'
    if re.search(r'\bprorrog\w*\b.{0,120}\bvalidade\b|\bvalidade\b.{0,120}\bprorrog\w*\b', first):
        return 'validity_extension'
    if re.search(r'\b(?:fica autorizad[oa]|autorizo|autorizar)\b.{0,200}\bconcurso publico\b', first):
        return 'authorization'
    if re.search(r'\b(?:abertura das inscricoes|concurso publico para provimento|edital de abertura)\b', first):
        return 'opening'
    return 'concurso_reference'


def extract_plaintext_links(pages):
    """Keep literal PDF URLs and explicitly label whitespace or line-wrap reconstruction."""
    if not isinstance(pages, list) or any(not isinstance(page, dict) or type(page.get('page')) is not int
                                          or not isinstance(page.get('text'), str) for page in pages):
        raise ValueError('Invalid source pages for URL extraction')
    origin = r'(?:https?\s*:\s*/\s*/|www\s*\.\s*)'
    domain = r'[A-Za-z0-9](?:[A-Za-z0-9-]|\s*\.\s*)*?\s*\.\s*(?:(?:com|org|gov|jus|mp|edu|leg|net)\s*\.\s*br|br|org|com|net)'
    pattern = origin + domain + r'(?::\d+)?(?:/[^\s<>"\]\)};,]*)?'
    links, seen = [], set()
    for page in pages:
        text = page['text']
        for match in re.finditer(pattern, text, re.I):
            literal = match.group().rstrip('.,;:')
            normalized = re.sub(r'\s+', '', literal)
            url = normalized if normalized.lower().startswith(('http://', 'https://')) else 'https://' + normalized
            try:
                parsed = urlsplit(url)
                port = parsed.port
            except ValueError:
                continue
            if not parsed.hostname or parsed.username or parsed.password or port not in (None, 443, 80):
                continue
            url = urlunsplit(parsed._replace(scheme='https'))
            if url in seen:
                continue
            links.append({'url': url, 'literal': literal, 'page': page['page'],
                          'evidence': text[max(0, match.start() - 180):min(len(text), match.end() + 180)],
                          'confidence': 'literal' if literal == url else 'normalized_whitespace_or_https'})
            seen.add(url)
    return links


def _act_url(observation_url, identifier):
    parsed = urlsplit(observation_url)
    if parsed.fragment:
        # Form editions share an endpoint; retain their identity when naming individual acts.
        identifier = hashlib.sha256((parsed.fragment + '\n' + identifier).encode()).hexdigest()[:24]
    return urlunsplit(parsed._replace(fragment='ato-' + identifier))


def _document_lead(source, observation, document, block, publication_id, bounded_start, bounded_end):
    from .documents import candidate_evidence
    text = '\n'.join(line['text'] for line in block).strip()
    if len(text) < 60 or not re.search(r'\bconcurso\s+p[uú]blico\b', text, re.I):
        return None
    identifiers = _notice_identifiers(text)
    headings = [index for index, line in enumerate(block[:12]) if _heading(line['text'])]
    explicit_start = bool(headings and headings[0] < 8)
    numbers = [line['page'] for line in block]
    contiguous = set(numbers) == set(range(min(numbers), max(numbers) + 1))
    isolated = bounded_end and explicit_start and contiguous and len(identifiers) <= 1
    if headings and re.search(r'licita[çc][ãa]o|preg[ãa]o|contrato|credenciamento', block[headings[0]]['text'], re.I):
        isolated = False
    # A tail of a different act can precede the next identifiable heading on the same page.
    if headings and headings[0] > 0:
        prefix = '\n'.join(line['text'] for line in block[:headings[0]])
        institution_prefix = re.match(r'\s*(?:Secretaria|Prefeitura|Câmara|Tribunal|Universidade|Instituto|Fundação|Empresa|Academia|Ministério|Polícia)\b', prefix, re.I)
        if not institution_prefix or re.search(r'\b(?:cargos?|[áa]rea|inscri[çc][ãa]o|vagas?|regime|celetista|estatut[aá]rio)\b', prefix, re.I):
            isolated = False
    by_page = {}
    for line in block:
        by_page.setdefault(line['page'], []).append(line['text'])
    pages = [{'page': page, 'text': '\n'.join(lines)} for page, lines in by_page.items()]
    links = extract_plaintext_links(pages)
    institution = _institution(text, observation)
    identifier = publication_id or hashlib.sha256((str(numbers[0]) + '\n' + text[:300]).encode()).hexdigest()[:20]
    url = _act_url(observation['url'], identifier)
    title = ' '.join((text.splitlines()[headings[0]] if headings else text.splitlines()[0]).split())[:180]
    if identifiers:
        title += ' — Edital ' + identifiers[0]['identifier']
    missing = ([] if isolated else ['act_boundary']) + ([] if identifiers else ['notice_identifier'])
    if not institution:
        missing.append('institution')
    if len(identifiers) > 1:
        missing.append('single_contest')
    preserved = {key: document[key] for key in ('url', 'sha256', 'archive_key', 'source_url', 'original_sha256', 'original_archive_key', 'content_format', 'media_type') if key in document}
    act = {**preserved, 'url': url if isolated else document['url'],
           'download_url': document['url'], 'edition_url': observation['url'],
           'kind': 'gazette_act', 'act_isolated': isolated, 'status': document['status'],
           'pages': pages, 'evidence': candidate_evidence(pages, observation.get('research_context', {}).get('role_terms', [])), 'links': [link['url'] for link in links],
           'act_sha256': hashlib.sha256(text.encode()).hexdigest(), 'publication_id': publication_id,
           'boundary_evidence': {'method': 'configured_publication_marker' if bounded_end else 'pdf_heading_fragment',
                                 'start_confirmed': bounded_start or explicit_start, 'end_confirmed': bounded_end}}
    metadata = {key: observation[key] for key in ('published_at', 'journal_id', 'caderno', 'jurisdiction_hint', 'edition_type', 'geography', 'source_definition', 'research_context') if key in observation}
    return {**metadata, 'url': url, 'parent_url': observation['url'], 'edition_url': observation['url'],
            'title': title, 'institution': institution, 'page': numbers[0], 'pages': sorted(set(numbers)),
            'excerpt': text[:1500], 'act_text': text, 'notice_identifiers': identifiers,
            'literal_links': links, 'documents': [act], 'discovery': {
                'kind': _kind(text), 'confidence': 'bounded_publication' if isolated else 'fragment',
                'missing': missing, 'it_mentioned': any(_normalized(term) in _normalized(text) for term in observation.get('research_context', {}).get('role_terms', []))}}


def extract_gazette_leads(source, observation):
    """Return independently identified diary leads without inferring eligibility or vacancies."""
    if not isinstance(source, str) or not source or not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Invalid diary observation')
    documents = observation.get('documents', [])
    if not isinstance(documents, list):
        raise ValueError('Invalid diary documents')
    leads, seen = [], set()
    for document in documents:
        if not isinstance(document, dict) or document.get('kind') not in ('gazette_page', 'gazette_edition') or document.get('status') not in ('extracted', 'extracted_partial'):
            continue
        pages = document.get('pages')
        if not isinstance(pages, list) or any(not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                                              or not isinstance(page.get('text'), str) for page in pages):
            raise ValueError('Invalid extracted diary pages')
        config = observation.get('source_definition', {}).get('config', {}).get('act_boundary', {})
        for block, publication_id, start, end in _blocks(config, pages):
            if not block:
                continue
            lead = _document_lead(source, observation, document, block, publication_id, start, end)
            if lead is not None and lead['url'] not in seen:
                leads.append(lead)
                seen.add(lead['url'])
    return leads
