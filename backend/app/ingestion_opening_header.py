"""Read explicit dated opening headers and operative issuers from bounded native PDF previews."""
import re
from datetime import date

from collectors.banks import normalized

NATIVE_IDENTITY_POLICY = 3

MONTHS = {name: index + 1 for index, name in enumerate(('janeiro', 'fevereiro', 'marco', 'abril', 'maio',
    'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'))}
HEADER = re.compile(r'^\s*EDITAL(?:\s+DE\s+ABERTURA|(?:\s+GERAL)?\s+DE\s+CONCURSO\s+P[ÚU]BLICO|\s+GERAL)?\s*(?:N[.º°O\s]*)?(\d{1,8})'
    r'(?:\s*[-–—]\s*([^,\n]{2,200}))?\s*,?\s+DE\s+(\d{1,2})\s+DE\s+'
    r'([A-ZÇçÁáÃãÕõÔôÊêÉéÍíÚú]+)\s+DE\s+((?:19|20)\d{2})\s*$', re.I)


def opening_preview_identity(pages, expected_issuer):
    """Require one dated edital plus an explicit operative employer; never use a URL or ordinal as identity."""
    if (not isinstance(pages, list) or not 1 <= len(pages) <= 2
            or not isinstance(expected_issuer, str) or not expected_issuer.strip() or len(expected_issuer) > 1000
            or any(not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] != index + 1
                   or not isinstance(page.get('text'), str) or len(page['text']) > 100000
                   or not isinstance(page.get('validation'), dict) or page['validation'].get('accepted') is not True for index, page in enumerate(pages))):
        raise ValueError('Opening identity requires at most two accepted sequential native pages and an explicit issuer')
    headers = _headers(pages)
    if not headers:
        return {'state': 'unconfirmed', 'reason': 'explicit_dated_opening_header_missing'}
    if len(headers) != 1 or headers[0]['page'] != 1:
        return {'state': 'unconfirmed', 'reason': 'conflicting_or_unbounded_opening_headers'}
    header = headers[0]
    first = pages[0]['text']
    before, following = first[:header['start']], first[header['end']:]
    boundary = re.search(r'^\s*(?:EDITAL|PORTARIA|ATO|AVISO|EXTRATO)\s*(?:N[.º°O\s]*)?\d+[^\n]*$', following, re.I | re.M)
    if boundary is not None:
        following = following[:boundary.start()]
    issuer = _operative_issuer(following, expected_issuer)
    registration = None
    if issuer is None:
        from .ingestion_registration_issuer import registration_issuer
        folded, positions = _normalized_positions(following[:12000])
        registration = registration_issuer(following, expected_issuer, folded, positions)
        if registration is None:
            return {'state': 'unconfirmed', 'reason': 'operative_employing_issuer_unconfirmed'}
        issuer = registration['passage']
    metadata = _metadata_block(before[-1200:])
    formal = _formal_issuer(metadata, expected_issuer)
    from .ingestion_executive_opening import heading_issuer_context
    heading_context = heading_issuer_context(before[-1200:], header['header_issuer'], expected_issuer)
    if not _header_issuer_compatible(header['header_issuer'], expected_issuer, formal):
        if heading_context is None:
            return {'state': 'unconfirmed', 'reason': 'header_issuer_conflicts_with_operative_employer'}
    publication = _publication_date(metadata)
    if publication['state'] == 'conflicting':
        return {'state': 'unconfirmed', 'reason': 'conflicting_explicit_publication_dates'}
    issuer_proof = {'name': expected_issuer, 'page': 1, 'passage': issuer, 'formal_metadata': formal}
    if heading_context is not None:
        issuer_proof['same_act_heading_context'] = heading_context
    if registration is not None:
        issuer_proof.update(registration)
    return {'state': 'verified', 'notice_id': header['notice_id'], 'issued_on': header['issued_on'],
            'published_on': publication['date'], 'header': header,
            'issuer': issuer_proof,
            'publication': publication}


def dated_notice_header(text):
    """Read one complete literal dated edital header, leaving malformed or descriptive rows unresolved."""
    if not isinstance(text, str) or len(text) > 2000:
        raise ValueError('Invalid dated notice header')
    match = HEADER.fullmatch(text)
    if match is None:
        return None
    number, issuer, day, month, year = match.groups()
    month_number = MONTHS.get(normalized(month))
    if month_number is None:
        return None
    try:
        issued = date(int(year), month_number, int(day)).isoformat()
    except ValueError:
        return None
    return {'notice_id': f'{int(number)}/{year}', 'issued_on': issued,
            'header_issuer': issuer, 'literal': text.strip()}


def _headers(pages):
    headers = []
    for page in pages:
        offset = 0
        for line in page['text'][:5000].splitlines(keepends=True):
            if len(line) <= 2000:
                header = dated_notice_header(line)
                if header is not None:
                    headers.append({**header, 'page': page['page'], 'start': offset, 'end': offset + len(line)})
            offset += len(line)
    return headers


def _metadata_block(prefix):
    lines = []
    for line in reversed(prefix.splitlines(keepends=True)):
        if not line.strip():
            lines.append(line)
        elif re.match(r'^\s*(?:[ÓO]rg[aã]o:|Publicado\s+em:)', line, re.I):
            lines.append(line)
        else:
            break
    return ''.join(reversed(lines))


def _formal_issuer(prefix, expected):
    lines = re.findall(r'^\s*[ÓO]rg[aã]o:\s*([^\n]+)$', prefix[-1200:], re.I | re.M)
    if len(lines) != 1 or normalized(lines[0].split('/')[-1].strip()) != normalized(expected):
        return None
    return lines[0].strip()


def _header_issuer_compatible(header, expected, formal):
    if header is None or normalized(header) == normalized(expected):
        return True
    folded = normalized(header)
    if re.search(r'\b(?:tribunal|ministerio|universidade|instituto|prefeitura|fundacao|secretaria|conselho|assembleia|camara|defensoria|procuradoria)\b', folded):
        return False
    region = re.findall(r'\b(\d+)\s*[ao]?\s+(?:regiao|circunscricao)\b', folded)
    expected_regions = re.findall(r'\b(\d+)\s*[ao]?\s+(?:regiao|circunscricao)\b', normalized(expected))
    if region and region != expected_regions:
        return False
    # This is local same-act evidence, not an inferred acronym or a reusable institution alias.
    return formal is not None


def _operative_issuer(text, expected):
    folded, positions = _normalized_positions(text[:12000])
    issuer = re.escape(normalized(expected))
    title = r'(?:(?:presidente|diretor|diretora|reitor|reitora|prefeito|prefeita|secretario(?:-executivo)?(?: adjunto)?|secretaria(?:-executiva)?(?: adjunta)?)\s+(?:do|da)\s+)?'
    pattern = r'\b(?:o|a)\s+' + title + issuer + r'\s*,(?P<body>.{0,1800}?)\btorna publica\s+a\s+realizacao\s+de\s+concurso publico\b'
    matches = list(re.finditer(pattern, folded))
    from .ingestion_registration_issuer import OPERATIVE
    first_operation = re.search(r'\b' + OPERATIVE, folded)
    if len(matches) != 1 or first_operation is None or matches[0].end() != first_operation.end():
        return None
    passage = matches[0].group(0)
    if not _legal_qualifier(matches[0]['body']):
        return None
    from .ingestion_executive_opening import executive_qualifier, executive_statement_prefix
    if executive_qualifier(matches[0]['body']) and not executive_statement_prefix(text[:positions[matches[0].start()]]):
        return None
    if re.search(r'\b(?:retifica|homologa|processo seletivo simplificado)\b', passage):
        return None
    # The exact operative issuer is required; a DOU Órgão line or a publisher's label is insufficient.
    match = matches[0]
    return text[positions[match.start()]:positions[match.end() - 1] + 1]


def _legal_qualifier(body):
    # Only a finite legal-citation grammar may intervene before the operative
    # verb. An arbitrary statement can introduce a different employing subject.
    body = body.strip(' ,')
    if not body:
        return True
    clauses = [part.strip() for part in body.split(',')]
    if clauses[0] == 'tendo em vista a legislacao':
        return len(clauses) == 1
    from .ingestion_executive_opening import executive_qualifier
    if executive_qualifier(body):
        return True
    if not re.fullmatch(r'tendo em vista o disposto no inciso [ivxlcdm]+', clauses[0]):
        return False
    number = r'\d[\d.]*[oa]?'
    statute = r'lei(?: federal)? n[.oº° ]*' + number
    norm = r'(?:lei(?: federal)?|decreto(?: federal)?|resolucao(?: (?:do|da) [a-z ]{1,100})?(?: \([a-z]{1,12}\))?|resolucao [a-z]{1,12}) n[.oº° ]*' + number
    citation = r'(?:do|nos?) (?:art\. |artigos? )' + number + r'(?: e ' + number + r')? da (?:' + statute + r'|constituicao da republica federativa do brasil de \d{4})'
    dated = r'de \d{1,2} de (?:' + '|'.join(MONTHS) + r') de \d{4}(?: \(regulamento do concurso\))?'
    allowed = r'(?:' + citation + r'|(?:e )?(?:na|no|da|do) ' + norm + r'|' + dated + r'|e suas alteracoes|e)'
    return all(re.fullmatch(allowed, clause) is not None for clause in clauses[1:])


def _normalized_positions(text):
    folded, positions = [], []
    for index, original in enumerate(text):
        for character in normalized(original):
            if character.isspace():
                if not folded or folded[-1] == ' ':
                    continue
                character = ' '
            folded.append(character)
            positions.append(index)
    return ''.join(folded), positions


def _publication_date(text):
    matches = re.findall(r'^\s*Publicado\s+em:\s*(\d{2})/(\d{2})/((?:19|20)\d{2})(?:\s*\|[^\n]*)?\s*$', text, re.I | re.M)
    dates = set()
    for day, month, year in matches:
        try:
            dates.add(date(int(year), int(month), int(day)).isoformat())
        except ValueError:
            return {'state': 'conflicting', 'date': None, 'passage': None}
    if len(dates) > 1:
        return {'state': 'conflicting', 'date': None, 'passage': None}
    if not dates:
        return {'state': 'unconfirmed', 'date': None, 'passage': None}
    original = re.search(r'\bPublicado\s+em:\s*\d{2}/\d{2}/(?:19|20)\d{2}\b', text, re.I)
    return {'state': 'confirmed', 'date': next(iter(dates)), 'page': 1, 'passage': original.group(0)}
