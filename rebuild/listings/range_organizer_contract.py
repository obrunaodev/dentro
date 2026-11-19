"""Find an organizer contract from the issuer declaration and PNCP's bounded sequence tail."""
from datetime import date, timedelta
import json
import re
from urllib.parse import urlencode

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.organizer_preopening import pncp_contract
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_organizer import _GAZETTE

_INDEX = 'https://pncp.gov.br/api/consulta/v1/contratos'
_ORG = 'https://pncp.gov.br/api/pncp/v1/orgaos'
_LIMIT = 1024 * 1024
_TAIL = 4
_PAGE_SIZE = 50
_TRANSIENT = {'transport_TimeoutError', 'transport_ConnectionResetError', 'transport_RemoteDisconnected'}
_SELECTION = re.compile(r'^(?:A|O) (.{2,180}?) (?:foi definid[ao]|foi escolhid[ao]) como banca '
                        r'(?:examinadora|organizadora) do concurso para ([^.;]{2,100})[.]', re.I)


def _qualified_scope(response):
    page = json.loads(response.raw)
    content = page.get('conteudo') if isinstance(page, dict) else None
    if not isinstance(content, str):
        raise ValueError('organizer_issuer_page_missing_content')
    html = read_archive_html(Response(response.url, content.encode(), 200, {}))
    paragraphs = [node for node in html.nodes if node['tag'] == 'p']
    for previous, current in zip(paragraphs, paragraphs[1:]):
        selection = _SELECTION.match(' '.join(''.join(current['text']).split()))
        if selection is None:
            continue
        links = {node['attrs'].get('href', '') for node in html.links
                 if any(parent is previous for parent in node['parents']) and 'href' not in node['ambiguous_attrs']}
        authority = {url.replace('/en/web/', '/web/') for url in links if _GAZETTE.fullmatch(url)}
        text = normalized(''.join(previous['text']))
        roles = [part.strip() for part in re.split(r',|\s+e\s+', selection[2])]
        allocation = []
        for role in roles:
            amounts = re.findall(r'\b([1-9]\d{0,4}) para ' + re.escape(normalized(role)) + r'\b', text)
            if len(amounts) != 1:
                break
            allocation.append({'title': role, 'vacancies': int(amounts[0])})
        if len(authority) == 1 and 'autorizou' in text and 0 < len(allocation) == len(roles) <= 8:
            yield selection[1], allocation, authority.pop()


def _index_url(cnpj, window, page):
    start, end = window
    query = {'dataInicial': (start - timedelta(days=2)).strftime('%Y%m%d'), 'dataFinal': end.strftime('%Y%m%d'),
             'cnpjOrgao': cnpj, 'pagina': page, 'tamanhoPagina': _PAGE_SIZE}
    return _INDEX + '?' + urlencode(query)


def _contract_ids(fetch, parent, cnpj, window, name):
    by_year = {}
    listed = {}
    pages = 1
    for number in range(1, 3):
        if number > pages:
            break
        url = _index_url(cnpj, window, number)
        response = _direct(fetch, url, parent, absent=(204,))
        if response.status == 204 and number == 1:
            return []
        if response.status != 200:
            raise ValueError('organizer_contract_index_unavailable')
        index = json.loads(response.raw)
        if not isinstance(index, dict):
            raise ValueError('organizer_contract_index_shape')
        pages, records = index.get('totalPaginas'), index.get('data')
        if (type(pages) is not int or not number <= pages <= 2
                or not isinstance(records, list) or len(records) > _PAGE_SIZE):
            raise ValueError('organizer_contract_index_budget')
        for row in records:
            control = row.get('numeroControlePNCP') if isinstance(row, dict) else None
            if not isinstance(control, str):
                raise ValueError('organizer_contract_index_identity_missing')
            match = re.fullmatch(cnpj + r'-2-([0-9]{6,9})/([0-9]{4})', control)
            if match:
                sequence, year = map(int, match.groups())
                if sequence and window[0].year <= year <= window[1].year:
                    by_year.setdefault(year, []).append((sequence, url))
                    supplier = row.get('nomeRazaoSocialFornecedor')
                    if isinstance(supplier, str) and _legal_name(supplier) == _legal_name(name):
                        listed.setdefault((year, sequence), url)
    if len(listed) > _TAIL:
        raise ValueError('organizer_contract_listed_candidate_budget')
    for year, found in sorted(by_year.items()):
        sequence, index = max(found)
        # The public date index can lag the per-record endpoint. Check a fixed
        # number of successors under the same issuer and the indexed year.
        for number in range(max(1, sequence - 1), sequence + _TAIL + 1):
            listed.setdefault((year, number), index)
    return [(f'{_ORG}/{cnpj}/contratos/{year}/{number}', index)
            for (year, number), index in sorted(listed.items())]


def _direct(fetch, url, parent=None, *, absent=()):
    try:
        try:
            response = fetch(url, parent=parent, limit=_LIMIT, timeout=10)
        except SourceFailure as error:
            if str(error) not in _TRANSIENT:
                raise
            response = fetch(url, parent=parent, limit=_LIMIT, timeout=10)
    except SourceFailure as error:
        status = next((code for code in absent if str(error) == f'http_{code}'), None)
        if status is None:
            raise
        return Response(url, b'', status, {})
    if response.url != url:
        raise ValueError('organizer_contract_source_redirected')
    return response


def _legal_name(value):
    return normalized(re.sub(r'\s*\([^()]+\)$', '', value))


def _matches(item, name, allocation, window):
    published = date.fromisoformat(item['published_on'])
    quantity = sum(role['vacancies'] for role in allocation)
    return (window[0] <= published <= window[1] and _legal_name(item['organizer']) == _legal_name(name)
            and re.search(r'\b(?:provimento de )?' + str(quantity) + r' (?:cargos|vagas)\b',
                          normalized(item['scope_as_printed'])) is not None)


def scan(root, window, fetch, profile):
    """Match a signed contract to one scoped organizer declaration and authorization."""
    cnpj = profile['issuer_cnpj']
    if not re.fullmatch(r'\d{14}', cnpj):
        raise ValueError('organizer_contract_issuer_unqualified')
    source = _direct(fetch, root)
    if source.status != 200:
        raise ValueError('organizer_issuer_page_unavailable')
    scopes = list(_qualified_scope(source))
    updates = []
    if len(scopes) == 1:
        name, allocation, authorization = scopes[0]
        for url, parent in _contract_ids(fetch, root, cnpj, window, name):
            response = _direct(fetch, url, parent, absent=(404, 410))
            if response.status not in (200, 404, 410):
                raise ValueError('organizer_contract_record_unavailable')
            item = pncp_contract(response, issuer_cnpj=cnpj, authorized_on=date.min)
            if item and _matches(item, name, allocation, window):
                updates.append(item | {'authorization_urls': [authorization], 'roles': allocation,
                                       'scope_source_url': source.url, 'scope_sha256': digest(source.raw)})
    return {'publications': [], 'editions': [], 'official_organizer_updates': updates if len(updates) == 1 else [],
            'gaps': [] if len(updates) == 1 else [{'url': root, 'reason': 'organizer_contract_match_unresolved'}],
            'archive_coverage': [{'url': root, 'sha256': digest(source.raw), 'scope': 'issuer and PNCP sequence tail'}]}


def replay(payload, item, directory, profile):
    """Rebuild the entire bounded search, including empty individual records."""
    def fetch(url, *, parent, limit, timeout):
        matches = {(row.get('sha256'), row['status']) for row in payload['requests']
                   if row['url'] == url and row['parent'] == parent and row['method'] == 'GET'
                   and not (row['status'] is None and row.get('error') in _TRANSIENT)}
        if len(matches) != 1:
            raise ValueError('organizer_contract_capture_ambiguous')
        checksum, status = matches.pop()
        if status in (204, 404, 410) and checksum is None:
            return Response(url, b'', status, {})
        if status != 200 or not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum):
            raise ValueError('organizer_contract_capture_invalid')
        path = directory / checksum
        if path.stat().st_size > limit:
            raise ValueError('organizer_contract_capture_too_large')
        raw = path.read_bytes()
        if digest(raw) != checksum:
            raise ValueError('organizer_contract_capture_changed')
        return Response(url, raw, status, {})

    window = tuple(date.fromisoformat(day) for day in payload['window'])
    if scan(payload['root_url'], window, fetch, profile)['official_organizer_updates'] != [item]:
        raise ValueError('organizer_contract_replay_changed')
    return item
