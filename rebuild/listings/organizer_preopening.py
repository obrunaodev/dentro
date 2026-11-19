"""Read organizer evidence before an opening edital exists."""

from datetime import date, datetime
import json
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import read_archive_html

_CONTRACT_URL = re.compile(r'https://pncp\.gov\.br/api/pncp/v1/orgaos/(\d{14})/contratos/(\d{4})/([1-9]\d{0,8})')
_OBJECT = re.compile(
    r'\b(?:organizar e realizar(?: o)?|organizacao e (?:realizacao|execucao) d[eo]) concurso publico\b')
_EXCLUSION = re.compile(r'\b(?:processo seletivo simplificado|temporari\w*|anulad\w*|rescindid\w*)\b')
_SELECTION = re.compile(r'\bselecion(?:a|ou) (?:[oa] )?(?P<organizer>[^\r\n]{2,120}?) '
                        r'(?:como banca organizadora|para organizar)\b', re.I)


def _evidence(organizer, stage, url, raw, published):
    return {'organizer': organizer, 'stage': stage, 'url': url, 'sha256': digest(raw),
            'published_on': published.isoformat()}


def pncp_contract(response, *, issuer_cnpj, authorized_on):
    """Read a scoped signed organizer contract as evidence for later contest matching."""
    url, raw = response.url, response.raw
    if response.status != 200 or len(raw) > 256 * 1024:
        return None
    try:
        row = json.loads(raw)
    except (UnicodeError, ValueError):
        return None
    match = _CONTRACT_URL.fullmatch(url)
    if match is None or issuer_cnpj != match[1] or not isinstance(row, dict):
        return None
    issuer, kind = row.get('orgaoEntidade'), row.get('tipoContrato')
    if not isinstance(issuer, dict) or issuer.get('cnpj') != issuer_cnpj:
        return None
    if not isinstance(kind, dict) or kind.get('id') != 1:
        return None
    contract_id = f'{issuer_cnpj}-2-{int(match[3]):06d}/{match[2]}'
    if row.get('numeroControlePNCP') != contract_id:
        return None
    organizer, subject = row.get('nomeRazaoSocialFornecedor'), row.get('objetoContrato')
    if not isinstance(organizer, str) or not 2 <= len(organizer.strip()) <= 200 or not isinstance(subject, str):
        return None
    value = normalized(subject)
    if not _OBJECT.search(value) or _EXCLUSION.search(value):
        return None
    try:
        signed = date.fromisoformat(row['dataAssinatura'])
        published = date.fromisoformat(row['dataPublicacaoPncp'].split('T', 1)[0])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not authorized_on <= signed <= published:
        return None
    return _evidence(organizer.strip(), 'contract_signed', url, raw, published) | {
        'pncp_id': contract_id, 'scope_as_printed': subject, 'signed_on': signed.isoformat()}


def official_announcement(response, *, issuer_root, authorized_on):
    """Read a selection announcement only from the caller's qualified issuer scope."""
    url, raw = response.url, response.raw
    source, root = urlsplit(url), urlsplit(issuer_root)
    prefix = root.path.rstrip('/') + '/'
    if (response.status != 200 or len(raw) > 1024 * 1024 or source.scheme != 'https'
            or source.netloc != root.netloc or not source.path.startswith(prefix)):
        return None
    try:
        page = read_archive_html(response)
    except (ValueError, UnicodeError):
        return None
    nodes = [node for node in page.nodes
             if any(parent['tag'] in ('main', 'article') for parent in node['parents'])]
    headings = [''.join(node['text']) for node in nodes if node['tag'] == 'h1']
    dates = {part for node in nodes if node['tag'] == 'span'
             for part in re.findall(r'\bPublicado em (\d{2}/\d{2}/\d{4})\b', ''.join(node['text']), re.I)}
    if len(headings) != 1 or len(dates) != 1:
        return None
    try:
        published_on = datetime.strptime(dates.pop(), '%d/%m/%Y').date()
    except ValueError:
        return None
    if published_on < authorized_on:
        return None
    match = _SELECTION.search(headings[0])
    if match is None:
        return None
    organizer = match['organizer'].strip()
    paragraphs = [normalized(''.join(node['text'])) for node in nodes if node['tag'] == 'p']
    if not any('concurso publico' in text and 'banca organizadora' in text and not _EXCLUSION.search(text)
               and re.search(r'\b' + re.escape(normalized(organizer)) + r'\b', text) for text in paragraphs):
        return None
    return _evidence(organizer, 'organizer_selected', url, raw, published_on)
