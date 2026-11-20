"""Review official linked vacancy annexes and rectifications in publication order."""

from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_department_roster import _member_notice
from rebuild.listings.range_http import OfficialFetch, SourceFailure
from rebuild.listings.range_unimontes_active import _pdf


_RELATED = re.compile(r'\b(?:retificacao|ato complementar|anulacao|revogacao|anexo)\b')
_REPLACE = re.compile(r'\b(?:fica substituid[oa] integralmente|fica integralmente substituid[oa])\b.{0,125}\b(?:anexo i\b|quadro geral de vagas)')
_WHOLE_CITY = re.compile(r'(?:todos com lotacao em|local de atuacao:)\s+([a-z][a-z \x27-]{1,79})\s*/\s*([a-z]{2})[.,]')
_AMENDMENT = re.compile(r'^(\d+)[ªa] retificacao\b')
_WORKPLACE = re.compile(r'\b(?:lotaca\w*|locais? de (?:atuacao|exercicio|trabalho)|campus|municipio de exercicio|'
                        r'anexo i\b|quadro geral de vagas|vagas)\b')
_SAFE_DEADLINE = re.compile(r'^fica (?:reaberto|prorrogado),?(?: em carater excepcional,)? o prazo para '
                            r'(?:apresentacao de impugnacao|inscricoes)\b')


def replacement_city(text, abbreviation):
    """Read a single location expressly assigned to a full replacement vacancy table."""
    replacement = _REPLACE.search(text[:25000])
    if not replacement:
        return None
    locations = {(m[1].strip(), m[2]) for m in _WHOLE_CITY.finditer(text, replacement.end())}
    if len(locations) != 1:
        return None
    city, uf = locations.pop()
    return city if uf == abbreviation.casefold() and ' ou ' not in city else None


def preserves_location(text):
    """Allow bounded deadline-only notices and hold unread or operative workplace changes."""
    clauses = re.split(r'\b[ivxlcdm]+\s*[–—-]\s+', text)
    for clause in clauses[1:]:
        if not _WORKPLACE.search(clause):
            continue
        if _SAFE_DEADLINE.match(clause) and not re.search(
                r'\b(?:substitui\w*|altera\w*|revoga\w*|anula\w*)\b', clause):
            continue
        return False
    return len(clauses) > 1 and not _WORKPLACE.search(clauses[0])


def amended_names(original, documents, abbreviation):
    """Apply only whole replacements and verify every later associated publication."""
    current = original
    for _, label, _, text in documents:
        if 'anulacao' in label or 'revogacao' in label:
            current = []
        elif city := replacement_city(text, abbreviation):
            current = [city]
        elif not preserves_location(text):
            current = []
    return current


def linked_documents(opening, bodies, deadline):
    """Acquire relevant PDFs from the opening's verified official department index."""
    facts = opening['facts']
    root = facts.get('department_index_url')
    if root is None:
        raise SourceFailure('official_amendment_index_unavailable')
    host = urlsplit(opening['source']['url']).hostname
    if urlsplit(root).hostname != host:
        raise SourceFailure('official_amendment_index_host_mismatch')
    fetch = OfficialFetch(root, {'hosts':[host]}, bodies, deadline)
    response = fetch(root)
    if response.url != root:
        raise SourceFailure('official_amendment_index_redirected')
    serial, year, day, url, related, _ = _member_notice(response, facts['department'], date.today())
    if (f'{serial}/{year}', day, url) != (opening['identity']['identifier'],
                                         opening['published_on'], opening['source']['url']):
        raise SourceFailure('official_amendment_opening_mismatch')
    selected = [(link, label) for link, label in related if _RELATED.search(label)]
    if len(selected) > 18:
        raise SourceFailure('official_amendment_inventory_limit')
    documents = []
    for link, label in selected:
        stamps = dates(label)
        if len(stamps) != 1 or not day <= (stamp := next(iter(stamps))) <= date.today().isoformat():
            raise SourceFailure('official_amendment_date_unverified')
        pages, checksum = _pdf(fetch, response, link, deadline)
        text = ' '.join(normalized(page) for page in pages)
        if not re.search(rf'\bedital\s+n[º°o.]?\s*0*{serial}/{year}\b', text[:6500]):
            raise SourceFailure('official_amendment_pdf_identity_mismatch')
        documents.append((stamp, label, checksum, text))
    ordered = sorted(documents)
    if len({stamp for stamp, _, _, _ in ordered}) != len(ordered):
        raise SourceFailure('official_amendment_publication_order_ambiguous')
    ordinals = [int(m[1]) for _, label, _, _ in ordered if (m := _AMENDMENT.search(label))]
    if ordinals != list(range(1, len(ordinals)+1)):
        raise SourceFailure('official_amendment_chain_incomplete')
    return ordered, digest(response.raw)
