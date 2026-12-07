"""Read exact event attachment listings and retain qualified pagination edges."""

from datetime import datetime
import re
from urllib.parse import quote, urlsplit

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings import dossier_ifmg as ifmg, dossier_unimontes as unimontes
from rebuild.listings import range_ibgp_status as ibgp, range_trt10_organizer as cebraspe
from rebuild.listings.dossier_event_discovery import EventFetch
from rebuild.listings.dossier_event_identity import Opening, _career, _issuer, CEBRASPE_OPENING
from rebuild.transport.http import SourceFailure


IBGP_FILES = 'https://arquivos1.ibgpconcursos.com.br/'
IBGP_TABS = {'editais': ('Editais', True), 'comunicados': ('Comunicados', True),
             'gabarito': ('Gabarito', False), 'prova': ('Prova', False),
             'resultados': ('Resultados', True), 'avisos': ('Avisos', False),
             'titulos': ('Titulos', False)}
CDN_TABS = ('arquivosEdital', 'arquivosGabarito')
INSTITUTION_TABS = {'unimontes': ('documents',), 'ifmg': ('documents',)}
PARENTS = 'parent_references'
PAGE_LIMIT = 12
ROW_LIMIT = 500
_FILE = re.compile(r'[^/\\?#%\x00-\x20\x7f][^/\\?#%\x00-\x1f\x7f]{0,199}')


def _date(value, pattern):
    if isinstance(value, str) and len(value) <= 24:
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            pass
    return None


def _attachment(row, names, target, date_format):
    if not isinstance(row, dict):
        return {'issue': 'unrecognized_attachment_row'}
    title, filename, stamp = (row.get(name) for name in names)
    if not isinstance(title, str) or not 0 < len(title.strip()) <= 500:
        return {'issue': 'unrecognized_attachment_title'}
    entry = {'title': title.strip(), 'listed_on': _date(stamp, date_format)}
    if not isinstance(filename, str) or not _FILE.fullmatch(filename) or filename in ('.', '..'):
        return {**entry, 'issue': 'unqualified_attachment_filename'}
    try:
        url = target(row, quote(filename, safe=''))
    except SourceFailure as error:
        return {**entry, 'issue': str(error)}
    suffix = filename.lower().rpartition('.')[2]
    if suffix not in ('pdf', 'html'):
        return {**entry, 'url': url, 'issue': 'unsupported_attachment_format'}
    return {**entry, 'url': url, 'format': suffix}


def _ibgp_protocol(fetch, event, tab):
    fetch.grant(event['url'])
    page = ibgp._read(fetch, event['url'], None)
    script = ibgp._script(page, 'concurso2.js', fetch)
    detail = ibgp.read_event_detail(fetch, page, script, event['id'])
    payload = decode(detail.raw)
    if (not isinstance(payload, dict) or type(payload.get('id')) is not int
            or payload['id'] != event['id'] or payload.get('nome') != event['title']
            or payload.get('exibirSite') is not True):
        raise SourceFailure('inventory_ibgp_event_changed')
    method, via_endpoint = IBGP_TABS[tab]
    wrapper = 'Provas' if tab == 'prova' else method
    block = re.search(rb'function lista' + wrapper.encode() + rb'\(\)\s*\{(.*?)(?=\n\s*function |</script>)',
                      page.raw, re.S)
    active = re.sub(rb'(?m)^\s*//[^\r\n]*', b'', block[1]) if block else b''
    template = (b'rest/concurso/download/edital/"+c.id+"/?file=site/anexos/'
                if via_endpoint else b'https://arquivos1.ibgpconcursos.com.br/site/anexos/')
    protocol = (rb'this[.]lista' + method.encode() + rb'\s*=\s*function\(id,[^{}]+\{\s*'
                rb'this[.]getRest\(this[.]path\s*\+\s*"' + tab.encode() + rb'/"\s*\+\s*id,')
    if (not re.search(protocol, script.raw)
            or not re.search(rb'this[.]path\s*=\s*this[.]url\s*\+\s*["\']concurso/["\']', script.raw)
            or (b'objConcurso.lista' + method.encode() + b'(concurso.id,') not in active
            or template + b'"+ concurso.id +"/"+c.nomeReal+' not in active):
        raise SourceFailure('inventory_ibgp_tab_protocol_unverified')
    return script.url


def _ibgp_target(event, tab, row, filename):
    identity = row.get('id')
    if type(identity) is not int or not 0 < identity < 10**13:
        raise SourceFailure('unqualified_attachment_id')
    path = f'site/anexos/{event["id"]}/{filename}'
    if IBGP_TABS[tab][1]:
        return f'{ibgp.CURRENT}rest/concurso/download/edital/{identity}/?file={path}'
    return IBGP_FILES + path


def _cebraspe_target(base, row, filename):
    if row.get('isGuid') is not False or row.get('tipoExtensaoArquivo') == '_explorer':
        raise SourceFailure('cebraspe_attachment_route_unqualified')
    return base + filename


def _next(response, base, number):
    header = response.headers.get('link')
    if header is None:
        return None
    if len(header) > 4096:
        raise SourceFailure('inventory_pagination_relation_unverified')
    targets = re.findall(r'<([^<>]+)>\s*;\s*rel\s*=\s*"?next"?(?=[\s;,]|$)', header, re.I)
    if not targets and not re.search(r'\brel\s*=\s*["\']?next\b', header, re.I):
        return None
    if len(targets) != 1:
        raise SourceFailure('inventory_pagination_relation_unverified')
    target = canonical_url(targets[0], response.url)
    route = urlsplit(target)
    if (target.partition('?')[0] != base or not re.fullmatch(r'(?:page|pagina)=' + str(number + 1), route.query)
            or route.query.partition('=')[0] != urlsplit(response.url).query.partition('=')[0] and number > 1):
        raise SourceFailure('inventory_pagination_scope_unverified')
    if number >= PAGE_LIMIT:
        raise SourceFailure('inventory_pagination_budget_exhausted')
    return target


def _cebraspe_event(fetch, proof):
    event = proof['event']
    current, pages = cebraspe._event_json(fetch, event['url'], None, allow_alias=True)
    expected = Opening(**proof['opening'])
    if (type(current.get('idEvento')) is not int or current['idEvento'] != event['id']
            or current['eventoURL'] != event['slug'] or current['eventoAno'] != expected.year
            or not _issuer(current['eventoNomeCompleto'], expected.issuer, expected.year)
            or not _career(current, expected)):
        raise SourceFailure('inventory_cebraspe_event_changed')
    titles = current.get('arquivosEdital')
    if not isinstance(titles, list) or len(titles) > ROW_LIMIT:
        raise SourceFailure('inventory_cebraspe_opening_unverified')
    originals = {(int(match[1]), int(match[2] or expected.year))
                 for row in titles if isinstance(row, dict) and isinstance(row.get('descricaoArquivo'), str)
                 if (match := CEBRASPE_OPENING.fullmatch(normalized(row['descricaoArquivo'])))}
    if originals != {(expected.number, expected.year)}:
        raise SourceFailure('inventory_cebraspe_opening_changed')
    return current, pages


def manifest(proof, route, directory, deadline, network):
    """Capture one qualified manifest page, including unsupported relations as separate gaps."""
    event = proof['event']
    tab = route['tab']
    if tab == PARENTS:
        return _parent_manifest(proof, route)
    fetch = EventFetch(event['url'], directory, deadline, network=network)
    result = {'route': route, 'entries': [], 'next': None, 'gaps': [], 'receipts': fetch.receipts}
    try:
        if event['organizer'] == 'cebraspe':
            result['request_url'] = event['receipts'][-1]['url']
            current, pages = _cebraspe_event(fetch, proof)
            result['parent'] = pages[-1]
            fields = ('descricaoArquivo', 'nomeArquivo', 'dataArquivo')
            base = f'{cebraspe.CDN}concursos/{event["slug"]}/arquivos/'
            result['entries'] = _rows(current.get(tab), fields, lambda row, name: _cebraspe_target(base, row, name),
                                      '%d/%m/%Y %H:%M')
            if tab == CDN_TABS[0] and current.get('aplicativos'):
                result['gaps'].append('external_application_routes_unqualified')
                apps = current['aplicativos']
                if isinstance(apps, list) and len(apps) <= 30:
                    result['unsupported_routes'] = _application_routes(apps)
        elif event['organizer'] == 'institution':
            result['request_url'] = event['url']
            reader = {'unimontes': unimontes, 'ifmg': ifmg}[event['reader']]
            result['parent'], result['entries'] = reader.inventory(fetch, event['url'], Opening(**proof['opening']))
        else:
            base = f'{ibgp.CURRENT}rest/concurso/{tab}/{event["id"]}'
            url = route.get('url', base)
            result['request_url'] = url
            if (route['page'] == 1 and url != base or route['page'] > 1 and not
                    re.fullmatch(re.escape(base) + r'\?(?:page|pagina)=' + str(route['page']), url)):
                raise SourceFailure('inventory_pagination_cursor_unverified')
            parent = _ibgp_protocol(fetch, event, tab)
            fetch.grant(url)
            response = ibgp._read(fetch, url, parent)
            if response.headers.get('content-type', '').partition(';')[0].lower() != 'application/json':
                raise SourceFailure('inventory_manifest_media_unverified')
            result['parent'] = {'url': response.url, 'sha256': digest(response.raw)}
            result['entries'] = _rows(decode(response.raw), ('nome', 'nomeReal', 'dataCriacaoFormatada'),
                                      lambda row, name: _ibgp_target(event, tab, row, name), '%d/%m/%Y')
            if 'link' in response.headers:
                result['pagination_header'] = response.headers['link'][:4096]
            result['next'] = _next(response, base, route['page'])
    except (ValueError, OSError, KeyError) as error:
        result['gaps'].append(str(error)[:240])
    return result


def _application_routes(apps):
    found = []
    for entry in apps:
        url = entry.get('link') if isinstance(entry, dict) else None
        try:
            found.append({'url': canonical_url(url), 'reason': 'external_application_route_unqualified'})
        except ValueError:
            found.append({'reason': 'external_application_route_unidentified'})
    return found


def _parent_manifest(proof, route):
    gazette = proof['opening']['gazette']
    source = {'url': proof['source'], 'sha256': proof['source_sha256']}
    parents = [{'kind': 'gazette', 'url': gazette}, {'kind': 'approved_opening', **source}]
    if 'appointment' in proof:
        parents.append({'kind': 'later_appointment', **proof['appointment']})
    for edge in proof['referrals']:
        if edge['kind'] == 'institution_href':
            parent = {'kind': 'official_directory', 'url': edge['parent'], 'sha256': edge['parent_sha256']}
            if parent not in parents:
                parents.append(parent)
    unsupported = ([{'url': source['url'], 'reason': 'employer_attachment_directory_unqualified'}]
                   if source['url'] != gazette else [])
    return {'route': route, 'parent': source, 'references': parents, 'entries': [], 'next': None, 'receipts': [],
            'gaps': [item['reason'] for item in unsupported], 'unsupported_routes': unsupported}


def _rows(rows, fields, target, date_format):
    if not isinstance(rows, list) or len(rows) > ROW_LIMIT:
        raise SourceFailure('inventory_manifest_rows_unverified')
    return [_attachment(row, fields, target, date_format) for row in rows]


def initial_routes(event):
    """Return the reviewed document tabs for the verified organizer."""
    tabs = (INSTITUTION_TABS.get(event.get('reader')) if event['organizer'] == 'institution'
            else {'cebraspe': CDN_TABS, 'ibgp': IBGP_TABS}.get(event['organizer']))
    if tabs is None:
        raise SourceFailure('inventory_organizer_protocol_unsupported')
    return [{'tab': tab, 'page': 1} for tab in (PARENTS, *tabs)]
