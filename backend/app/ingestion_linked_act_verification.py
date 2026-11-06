"""Verify a bounded linked final-act preview without granting document ownership."""
import hashlib
import re

from collectors.banks import normalized, public_url
from .ingestion_opening_header import dated_notice_header, _normalized_positions, _publication_date
from .ingestion_storage import identity
from .notice_details import canonical_notice_id


_OPERATION = re.compile(r'^\s*(?:[-*]\s*)?(?:\d+\s*[-.)]\s*)?(homologar|retificar|revogar|cancelar|anular|tornar sem efeito)\b', re.I | re.M)
_RESTRICTION = re.compile(r'\b(?:apenas|somente|exclusivamente|parcial(?:mente)?|ressalvad[oa]s?|'
                          r'exceto|com exclusao|(?:para|referente|relativ[oa]|limitad[oa]|restrit[oa]|quanto|em relacao|aplicavel|valid[oa]) '
                          r'(?:a|ao|aos|o|os|as|para o|para a) (?:cargo|cargos|especialidade|especialidades|bloco|blocos|'
                          r'unidade|unidades|localidade|localidades|municipio|municipios|regiao|regioes|campus|polos|candidatos))\b')
_SCOPE_STATEMENT = re.compile(
    r'\b(?:homologacao|resultado final|este (?:edital|ato))\b[^.\n]{0,240}'
    r'\b(?:cargo|cargos|especialidade|especialidades|unidade|unidades|municipio|municipios|regiao|regioes)\b')
_POST_ACT = re.compile(r'\b(?:homologacao|homologa|homologar|resultados?|lista|candidatos?)\b')
_RESULT_SECTION = re.compile(r'^\s*(?:-\s*)?\d+(?:\.\d+){1,4}\.?\s+[^.\n]{1,500}\s*-\s+candidatos (?:negros|com deficiencia)\s*$')
_EMPTY_RESULTS = re.compile(r'^\s*(?:[-*]\s*)?(?:\d+[.)]\s*)?\**\s*nao houve candidatos aprovados\s*\**\s*$')
_PUBLICATION_ORDER = re.compile(r'^\s*(?:[-*]\s*)?\d+\s*[-.)]\s*determinar a publicacao deste edital '
                                r'de homologacao de concurso, na integra, no diario oficial '
                                r'(?:da uniao|do estado|do municipio) e na pagina oficial do concurso\.\s*$')
_GOVERNING = re.compile(r'\b(?:nos termos d[oa]|regido pel[oa]|regulado pel[oa]|referente a[o]?)\s+'
                        r'edital(?:\s+geral)?(?:\s+de\s+(?:abertura|concurso\s+publico))?\s*'
                        r'(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b')
_EDITAL = re.compile(r'\bedital(?:\s+geral)?(?:\s+de\s+(?:abertura|concurso\s+publico))?\s*'
                     r'(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b')
_GLOBAL = re.compile(r'\bhomologar\s+(?:o concurso publico de provas destinado ao provimento de vagas '
                     r'do quadro de pessoal permanente|o resultado final do concurso publico)\b')


def verify_linked_final_act(document, pages, total_pages, notice, issuer_names, opening_text=None):
    """Return bounded cited evidence only for one whole-competition act with complete page coverage."""
    if (not isinstance(document, dict) or not public_url(document.get('url'))
            or not isinstance(document.get('sha256'), str) or not re.fullmatch(r'[a-f0-9]{64}', document['sha256'])
            or not isinstance(pages, list) or type(total_pages) is not int or not isinstance(notice, str)
            or not isinstance(issuer_names, list) or not issuer_names or len(issuer_names) > 10
            or any(not isinstance(name, str) or not name.strip() or len(name) > 200 for name in issuer_names)):
        raise ValueError('Invalid linked final-act verification input')
    edition = canonical_notice_id(notice)
    if (edition is None or not 1 <= total_pages <= 8 or len(pages) != total_pages
            or any(not isinstance(page, dict) or page.get('page') != index or type(page.get('page')) is not int
                   or not isinstance(page.get('text'), str) or len(page['text']) > 100000
                   or not isinstance(page.get('validation'), dict) or page['validation'].get('accepted') is not True
                   or page['validation'].get('stage') != 'layout' for index, page in enumerate(pages, 1))):
        return None
    first = pages[0]['text']
    headers = [(page['page'], number, header) for page in pages
               for number, line in enumerate(page['text'].splitlines(), 1)
               if len(line) <= 2000 and (header := dated_notice_header(re.sub(r'^\s*#{1,6}\s+', '', line))) is not None]
    other_headers = re.findall(r'^\s*(?:#{1,6}\s+)?(?:PORTARIA|ATO|AVISO|EXTRATO)\s+(?:N[.º°O\s]*)?\d+',
                               '\n'.join(page['text'] for page in pages), re.I | re.M)
    if len(headers) != 1 or headers[0][0] != 1 or other_headers:
        return None
    publication = _publication_date(first)
    if publication['state'] == 'conflicting':
        return None
    issuer = _issuer(first, issuer_names)
    if issuer is None:
        return None
    all_text = '\n'.join(page['text'] for page in pages)
    operations = _OPERATION.findall(all_text)
    if [normalized(operation) for operation in operations] != ['homologar']:
        return None
    folded, offsets = _normalized_positions(first)
    matches = list(_GLOBAL.finditer(folded))
    if len(matches) != 1:
        return None
    match = matches[0]
    end = folded.find(':', match.end(), min(len(folded), match.end() + 1200))
    if end < 0:
        return None
    clause = folded[match.start():end + 1]
    if not _complete_clause(clause, issuer_names, opening_text):
        return None
    refs = [canonical_notice_id('/'.join(pair)) for pair in _GOVERNING.findall(clause)]
    mentioned = [canonical_notice_id('/'.join(pair)) for pair in _EDITAL.findall(clause)]
    if refs != [edition] or mentioned != [edition] or _RESTRICTION.search(normalized(all_text)):
        return None
    start_pos, end_pos = offsets[match.start()], offsets[end] + 1
    remainder = first[end_pos:] + '\n' + '\n'.join(page['text'] for page in pages[1:])
    if _SCOPE_STATEMENT.search(normalized(remainder)):
        return None
    for line in remainder.splitlines():
        text = normalized(line)
        if not _POST_ACT.search(text):
            continue
        cells = [cell.strip() for cell in text.split('|') if cell.strip()]
        result_header = (len(cells) >= 2 and 'resultado' in cells
                         and not re.search(r'\b(?:campus|municipio|regiao|unidade|vagas?|localidade|polo)\b', text))
        result_section = (_RESULT_SECTION.fullmatch(text) is not None
                          and not re.search(r'\b(?:lista|homologacao|homologa|homologar|resultados?)\b', text))
        if not result_header and not result_section and _EMPTY_RESULTS.fullmatch(text) is None and _PUBLICATION_ORDER.fullmatch(text) is None:
            return None
    start_line = first[:start_pos].count('\n') + 1
    end_line = first[:end_pos].count('\n') + 1
    if not issuer['metadata_line'] < headers[0][1] < issuer['line'] < start_line:
        return None
    page_hashes = [{'page': page['page'], 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest()}
                   for page in pages]
    start = {'page': 1, 'line': headers[0][1], 'text_sha256': page_hashes[0]['text_sha256']}
    finish = {'page': 1, 'line': end_line, 'text_sha256': page_hashes[0]['text_sha256']}
    unit = {'unit_key': 'clause:' + identity({'sha256': document['sha256'], 'notice': edition,
                                             'start': start, 'end': finish}), 'start': start, 'end': finish}
    return {'unit': unit, 'url': document['url'], 'sha256': document['sha256'], 'notice_id': edition,
            'act_id': headers[0][2]['notice_id'], 'issued_on': headers[0][2]['issued_on'], 'publication': publication,
            'issuer': issuer, 'passage': first[start_pos:end_pos], 'page_hashes': page_hashes,
            'document_pages_checked': total_pages}


def _issuer(text, issuer_names):
    names = {normalized(' '.join(name.split())) for name in issuer_names}
    metadata = list(re.finditer(r'^\s*[ÓO]rg[aã]o:\s*([^\n]+)$', text, re.I | re.M))
    if len(metadata) != 1 or normalized(' '.join(metadata[0][1].split('/')[-1].split())) not in names:
        return None
    folded, offsets = _normalized_positions(text)
    declarations = []
    for name in names:
        pattern = (r'\b(?:o|a)\s+(?:diretor(?:a)?(?:-geral)?|reitor(?:a)?|presidente|secretario|secretaria)\s+'
                   r'(?:do|da)\s+' + re.escape(name) + r'\s*,.{0,1800}?\bresolve\s*:')
        declarations.extend(re.finditer(pattern, folded))
    if len(declarations) != 1:
        return None
    match = declarations[0]
    return {'name': match.group(0).split(',')[0], 'metadata': metadata[0].group(0).strip(),
            'metadata_line': text[:metadata[0].start()].count('\n') + 1,
            'declaration': text[offsets[match.start()]:offsets[match.end() - 1] + 1],
            'page': 1, 'line': text[:offsets[match.start()]].count('\n') + 1,
            'text_sha256': hashlib.sha256(text.encode()).hexdigest()}


def _complete_clause(clause, issuer_names, opening_text):
    # No free-form scope text may appear between the positive act and its exact edition reference.
    issuers = '|'.join(re.escape(normalized(' '.join(name.split()))) for name in issuer_names)
    opening = (r'homologar o concurso publico de provas destinado ao provimento de vagas do quadro de pessoal permanente do '
               r'(?:' + issuers + r')(?:, da carreira de (?P<career>[a-z0-9 ()-]{1,180}))?'
               r'|homologar o resultado final do concurso publico')
    notice = (r', nos termos do edital(?: geral)?(?: de (?:abertura|concurso publico))? '
              r'(?:n[.oº° ]*)?\d+\s*/\s*(?:19|20)\d{2}')
    date = r'\d{1,2} de [a-z]{4,12} de (?:19|20)\d{2}'
    suffix = (r'(?:, de ' + date + r')?(?:, publicado no (?:dou|diario oficial) de ' + date + r')?'
              r', e suas retificacoes, conforme especificado:')
    match = re.fullmatch('(?:' + opening + ')' + notice + suffix, clause)
    if match is None:
        return False
    career = match.group('career')
    if career is None:
        return True
    if re.search(r'\b(?:para|somente|apenas|exclusivamente|restrit[oa]|limitad[oa]|aplicavel|campus|municipio|cidade|regiao|unidade|localidade|polo)\b', career):
        return False
    if not isinstance(opening_text, str) or len(opening_text) > 250000:
        return False
    def tokens(value):
        return [word[:-1] if len(word) > 4 and word.endswith('s') else word
                for word in re.findall(r'[a-z0-9]+', normalized(value))]
    words = tokens(career)
    folded = normalized(opening_text[:5000])
    for match in re.finditer(r'concurso\s+publico[\s\S]{0,240}?carreira\s+de\s+', folded):
        heading = tokens(folded[match.end():match.end() + 240])
        trailing = heading[len(words):len(words) + 1]
        if heading[:len(words)] == words and (not trailing or trailing[0] in ('ano', 'edital')):
            return True
    return False
