"""Describe a contest using literal notice facts and the publication that led to it."""
import re
import unicodedata
from .research_context import interest_pattern


def canonical_notice_id(identifier):
    """Compare literal edital numbers without treating leading zeroes as different contests."""
    if identifier is None:
        return None
    if not isinstance(identifier, str):
        raise ValueError('Invalid edital identifier')
    match = re.fullmatch(r'\s*(\d+)\s*/\s*((?:19|20)\d{2})\s*', identifier)
    return f'{int(match[1])}/{match[2]}' if match else None


def notice_identifier(document):
    """Read an edital number from its header rather than a linked page or filename."""
    if not isinstance(document, dict):
        raise ValueError('Invalid notice document')
    pages = document.get('pages', [])
    if not isinstance(pages, list) or any(not isinstance(page, dict) or not isinstance(page.get('text'), str) for page in pages):
        raise ValueError('Invalid notice page text')
    if not pages:
        return None
    header = ''.join(char for char in unicodedata.normalize('NFKD', pages[0]['text'].casefold())
                     if not unicodedata.combining(char))
    header = ' '.join(header.split())[:2500]
    prefix = r'\bedital\s*(?:[a-z]+(?:[-/][a-z]+)?\s+){0,7}(?:n[.oº° ]*)?'
    number = r'(\d{1,3}(?:\.\d{3})+|\d+)'
    notice = re.search(prefix + number + r'\s*/\s*((?:19|20)\d{2})\b', header)
    if notice is None:
        suffix = r'(?:\s*[-–—]\s*[a-z]{2,12}(?:/[a-z]{2,12})?)?'
        notice = re.search(prefix + number + suffix + r',?\s+de\s+\d{1,2}\s+de\s+\w+\s+de\s+((?:19|20)\d{2})\b', header)
    # Brazilian thousands separators are spelling, not a different edital identity.
    return notice[1].replace('.', '') + '/' + notice[2] if notice else None


def governed_notice_ids(document):
    """Read explicit references to the opening edital governing a later numbered act."""
    if not isinstance(document, dict) or not isinstance(document.get('pages', []), list):
        raise ValueError('Invalid governed notice document')
    pages = document.get('pages', [])[:2]
    if any(not isinstance(page, dict) or not isinstance(page.get('text'), str) for page in pages):
        raise ValueError('Invalid governed notice page text')
    header = ''.join(char for char in unicodedata.normalize('NFKD', '\n'.join(page['text'] for page in pages).casefold())
                     if not unicodedata.combining(char))
    header = ' '.join(header.split())[:7000]
    references = re.findall(r'\b(?:regido|regulado|referente|relativo)\b.{0,55}\bedital\s*'
                            r'(?:de abertura\s*)?(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', header)
    return {canonical_notice_id('/'.join(value)) for value in references}


def document_notice_matches(observation, document):
    """Reject a different literal edital linked from an isolated diary act; unknown identity stays unknown."""
    if not isinstance(observation, dict) or not isinstance(document, dict):
        raise ValueError('Invalid contest evidence')
    origin = observation.get('diary_origin')
    if not isinstance(origin, dict) or origin.get('act_isolated') is not True:
        return None
    identifiers = observation.get('notice_identifiers', origin.get('notice_identifiers', []))
    if not isinstance(identifiers, list):
        raise ValueError('Invalid originating notice identifiers')
    expected = {canonical_notice_id(entry['identifier']) for entry in identifiers
                if isinstance(entry, dict) and isinstance(entry.get('identifier'), str)} - {None}
    governed = governed_notice_ids(document)
    if len(expected) == 1 and governed:
        return governed == expected
    actual = canonical_notice_id(notice_identifier(document))
    return actual in expected if len(expected) == 1 and actual is not None else None


def summarize_notice(observation, document, evidence, normalize):
    """Keep the edital identifier, organizing bank, IT roles and diary provenance together."""
    if not isinstance(observation, dict) or not isinstance(document, dict) or not isinstance(evidence, dict):
        raise ValueError('Invalid notice evidence')
    pages = document.get('pages', [])
    role_pattern = interest_pattern(observation, normalize) + r'(?:\s+[ivx]+)?(?!\w)'
    roles = {}
    for passage in evidence.get('role_status', []):
        text = ' '.join(passage['passage'].split())
        for match in re.finditer(role_pattern, normalize(text)):
            # Normalized matching locates user interests; the displayed title remains literal evidence.
            offsets = [index for index, char in enumerate(text)
                       for folded in unicodedata.normalize('NFKD', char.casefold()) if not unicodedata.combining(folded)]
            title = text[offsets[match.start()]:offsets[match.end() - 1] + 1]
            roles.setdefault(normalize(title), {'title': title, **passage})
    bank = _organizing_bank(evidence, pages, document, normalize)
    origin = document.get('diary_origin') or observation.get('diary_origin')
    return {'notice_id': notice_identifier(document),
            'notice_url': document.get('act_url') if document.get('kind') == 'gazette_act' else document['url'],
            'notice_sha256': document.get('act_sha256') if document.get('kind') == 'gazette_act' else document.get('sha256'),
            'issuer': notice_issuer(document),
            'banca': bank, 'it_roles': list(roles.values())[:12], 'diary_origin': origin,
            'source_authorities': observation.get('source_authorities', [])}


def notice_issuer(document):
    """Read the issuing institution from an opening heading, never its linking portal."""
    if not isinstance(document, dict):
        raise ValueError('Invalid issuer document')
    for page in document.get('pages', [])[:2]:
        text = ' '.join(page['text'].split())[:4500]
        institution = (r'(?:Empresa|Prefeitura|Município|Tribunal|Câmara|Assembleia|Universidade|'
                       r'Instituto Federal|Centro Federal|Colégio|Escola|Hospital|Ministério Público|Defensoria Pública|Agência|Autoridade)\b')
        ending = r'.{3,350}?)(?=,|\.(?:\s|$)|\s+CONCURSO\b|\s+EDITAL\b|\s+(?:torna|faz saber|estabelece)\b)'
        # A logo slogan can resemble an institution. The issuing officer's
        # explicit affiliation is stronger evidence than the first heading.
        match = re.search(r'\b(?:Diretor[- ]Presidente|Presidente|Reitor|Diretor[- ]Geral)\s+d[ao]\s+('
                          + institution + ending, text, re.I)
        if match is None:
            match = re.search(r'\b(?:[OA]\s+(?:(?:Diretor[- ]Presidente|Presidente|Reitor)[^,]{0,70}?\s+d[ao]\s+)?)?('
                              + institution + ending, text, re.I)
        if match:
            return {'name': match[1].strip(' –-'), 'source_url': document['url'],
                    'page': page['page'], 'passage': match[0]}
    return None


def _organizing_bank(evidence, pages, document, normalize):
    for page in pages[:4]:
        text = ' '.join(page['text'].split())
        match = re.search(r'\b(?:execu[çc][aã]o.{0,70}?responsabilidade|executad[oa].{0,60}?responsabilidade|'
                          r'contrato celebrado com|organiza[çc][aã]o.{0,40}?responsabilidade)\s+'
                          r'(?:(?:d[ao]|pel[ao]|a|o)\s+)?(.{2,220}?)(?=,|\.|;|\s+(?:at[eé]|sob|cuja|cuj[oa]s?|'
                          r'que|torna|faz saber|obedecidas|mediante)\b)', text, re.I)
        if match:
            name = match[1].strip()
            if ' ' not in name and len(name) <= 8:
                name = name.upper()
            return {'name': name, 'source_url': document['url'], 'page': page['page'], 'passage': match[0]}
    return None
