"""Read the public IBGP status indexes when the official edital delegates to them."""
import json
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_gazettes import _ScriptLinks
from rebuild.listings.range_http import SourceFailure


HOME = 'https://www.ibgpconcursos.com.br/'
CURRENT = 'https://novo.ibgpconcursos.com.br/'
AUTHORITY = re.compile(r'\bwww[.]ibgpconcursos[.]com[.]br e o canal oficial de comunicacao do certame\b')


def _read(fetch, url, parent):
    response = fetch(url, parent=parent)
    if response.status != 200 or response.url != url:
        raise SourceFailure('active_ibgp_source_response_unverified')
    return response


def _script(page, basename, fetch):
    parser = _ScriptLinks()
    parser.feed(page.raw.decode('ascii', errors='replace'))
    matches = {canonical_url(link, page.url) for link in parser.links if link.split('?', 1)[0] == 'js/' + basename}
    if len(matches) != 1 or any(urlsplit(url).hostname != urlsplit(page.url).hostname for url in matches):
        raise SourceFailure('active_ibgp_browser_script_unverified')
    return _read(fetch, matches.pop(), page.url)


def _public_statuses(fetch, source):
    legacy = _read(fetch, HOME, source)
    if re.search(rb'window[.]location[.]href\s*=\s*["\']https://novo[.]ibgpconcursos[.]com[.]br/?["\']', legacy.raw) is None:
        raise SourceFailure('active_ibgp_browser_redirect_unverified')
    home = _read(fetch, CURRENT, legacy.url)
    rest = _script(home, 'RestCandidato.js', fetch)
    listings = _script(home, 'concurso2.js', fetch)
    if not re.search(rb'this[.]url\s*=\s*["\']rest/["\']', rest.raw) or not re.search(
            rb'this[.]path\s*=\s*this[.]url\s*\+\s*["\']concurso/["\']', listings.raw):
        raise SourceFailure('active_ibgp_browser_routes_unverified')
    return [(_status_route(listings, method, endpoint, fetch), phase)
            for method, endpoint, phase in (('listaInscricoesEmAndamento', 'emAndamento', 'ongoing'),
                                            ('listaInscricoesEncerradas', 'encerradas', 'closed_listing'))]


def _status_route(listings, method, endpoint, fetch):
    pattern = (f'this[.]{method}\\s*=\\s*function\\([^{{]+{{\\s*this[.]getRest'
               f'\\(this[.]path\\s*\\+\\s*"{endpoint}"').encode()
    if not re.search(pattern, listings.raw):
        raise SourceFailure('active_ibgp_status_route_unverified')
    return _read(fetch, CURRENT + 'rest/concurso/' + endpoint, listings.url)


def read_event_detail(fetch, page, script, identity):
    """Read the detail endpoint exposed by the same public concurso script."""
    if (type(identity) is not int or identity <= 0 or not re.search(
            rb'this[.]get\s*=\s*function\(id,[^{}]+\{\s*this[.]getRest\(this[.]path\s*\+\s*id,',
            script.raw)):
        raise SourceFailure('active_ibgp_detail_route_unverified')
    rest = _script(page, 'RestCandidato.js', fetch)
    if not re.search(rb'this[.]url\s*=\s*["\']rest/["\']', rest.raw):
        raise SourceFailure('active_ibgp_detail_route_unverified')
    response = _read(fetch, CURRENT + f'rest/concurso/{identity}', script.url)
    if response.headers.get('content-type', '').split(';', 1)[0] != 'application/json':
        raise SourceFailure('active_ibgp_detail_media_unverified')
    return response


def _matches(response, institution, identity):
    rows = json.loads(response.raw)
    if not isinstance(rows, list) or len(rows) > 1500:
        raise SourceFailure('active_ibgp_status_rows_unverified')
    eligible = []
    opening = re.compile(r'concurso publico d[oa] ' + re.escape(normalized(institution))
                         + r'\s*-\s*edital n[º°o.]?\s*0*' + re.escape(identity))
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('nome'), str):
            raise SourceFailure('active_ibgp_status_row_unrecognized')
        if opening.fullmatch(normalized(row['nome'])):
            eligible.append(row)
    return eligible


def official_status(fetch, source, pages, institution, identity):
    """Confirm a unique ongoing row against both current status indexes."""
    if not any(AUTHORITY.search(normalized(page)) for page in pages):
        return None
    statuses = _public_statuses(fetch, source)
    matches = [(row, phase) for response, phase in statuses for row in _matches(response, institution, identity)]
    if len(matches) != 1 or matches[0][1] != 'ongoing':
        return None
    row, _ = matches[0]
    if (type(row.get('id')) is not int or row['id'] <= 0 or row.get('statusInscricao') is not False
            or not isinstance(row.get('tipo'), dict) or row['tipo'].get('nome') != 'CONCURSO PÚBLICO'):
        raise SourceFailure('active_ibgp_current_status_unverified')
    return {'kind': 'official_banca_status', 'status': 'ongoing', 'registration': 'closed',
            'source_id': row['id'], 'receipts': [{'url': response.url, 'sha256': digest(response.raw), 'phase': phase}
                                                for response, phase in statuses]}
