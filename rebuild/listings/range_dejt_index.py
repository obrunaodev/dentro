"""Read the publicly linked DEJT administrative edition index for a verified court."""
from datetime import date, datetime
import re
from urllib.parse import parse_qs, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_http import SourceFailure


DEJT_ROOT = 'https://dejt.jt.jus.br/dejt/'
ADMIN_PATH = '/dejt/f/n/diariocon'
ADMIN_LABEL = re.compile(r'edicao (\d{1,9})/(20\d\d) - caderno do trt da (\d{1,2})ª regiao - administrativo')


def _caption(node):
    return normalized(' '.join(node['text']))


def _targets(response, accept):
    reader = read_archive_html(response)
    urls = set()
    for node in reader.links:
        if not accept(node):
            continue
        try:
            urls.add(canonical_url(node['attrs']['href'], response.url))
        except ValueError:
            continue
    return urls


def _publisher_route(home, fetch):
    direct = _targets(home, lambda node: 'diario eletronico da jt' in _caption(node))
    if DEJT_ROOT in direct:
        return fetch(DEJT_ROOT, parent=home.url)
    host = urlsplit(home.url).hostname
    services = _targets(home, lambda node: _caption(node) == 'diarios eletronicos')
    if services:
        urls = {url for url in services if urlsplit(url).hostname == host and urlsplit(url).path == '/servicos/'
                and parse_qs(urlsplit(url).query) == {'pagina': ['pje/diarios.php']}}
        if len(urls) != 1 or urls != services:
            raise SourceFailure('dejt_court_services_unverified')
        service = fetch(urls.pop(), parent=home.url)
        links = _targets(service, lambda node: _caption(node) == 'acesso ao diario eletronico da justica do trabalho (dejt)')
        if links != {DEJT_ROOT}:
            raise SourceFailure('dejt_court_publisher_link_unverified')
        return fetch(links.pop(), parent=service.url)
    display = home
    for label in ('diario eletronico', 'diario eletronico da justica do trabalho (dejt)'):
        internal = {url for url in _targets(display, lambda node: _caption(node) == label)
                    if urlsplit(url).hostname == host and not urlsplit(url).query}
        if len(internal) != 1:
            raise SourceFailure('dejt_court_publisher_navigation_unverified')
        display = fetch(internal.pop(), parent=display.url)
    links = _targets(display, lambda node: _caption(node) == 'edicoes anteriores')
    if links != {DEJT_ROOT.rstrip('/')}:
        raise SourceFailure('dejt_court_publisher_link_unverified')
    publisher = fetch(links.pop(), parent=display.url)
    if publisher.url != DEJT_ROOT:
        raise SourceFailure('dejt_publisher_archive_redirect_unverified')
    return publisher


def _admin_link(publisher):
    reader = read_archive_html(publisher)
    routes = set()
    for node in reader.nodes:
        if node['tag'] != 'img' or normalized(node['attrs'].get('alt', '')) != 'ler cadernos administrativos':
            continue
        anchors = [parent for parent in node['parents'] if parent['tag'] == 'a' and parent['attrs'].get('href')]
        if len(anchors) != 1:
            raise SourceFailure('dejt_admin_caption_unverified')
        parts = urlsplit(canonical_url(anchors[0]['attrs']['href'], publisher.url))
        # The public GET index also works without forwarding the anonymous JSF session path.
        path = parts.path.split(';jsessionid=', 1)[0]
        if (parts.hostname != urlsplit(DEJT_ROOT).hostname or path != ADMIN_PATH
                or parse_qs(parts.query) != {'pesquisacaderno': ['A'], 'evento': ['y']}):
            raise SourceFailure('dejt_admin_caption_unverified')
        routes.add(parts._replace(path=path).geturl())
    if len(routes) != 1:
        raise SourceFailure('dejt_admin_link_unverified')
    return routes.pop()


def admin_edition(response, court, window):
    """Bind the exact regional administrative row to its printed issue and disclosure date."""
    reader = read_archive_html(response)
    sections = [node for node in reader.nodes if node['attrs'].get('id') == 'corpo:formulario:tabela-jud']
    if len(sections) != 1:
        raise SourceFailure('dejt_admin_edition_table_unverified')
    section, = sections
    scoped = [node for node in reader.nodes if any(owner is section for owner in node['parents'])]
    legends = [node for node in scoped if node['tag'] == 'legend']
    title = re.fullmatch(r'cadernos judiciarios e administrativos por tribunal \((\d+)\)', _caption(legends[0])) if len(legends) == 1 else None
    rows = [node for node in scoped if node['tag'] == 'tr' and _caption(node).startswith(tuple('0123456789'))]
    if title is None or not 1 <= len(rows) <= 64 or int(title[1]) != len(rows):
        raise SourceFailure('dejt_admin_edition_count_unverified')
    matches = []
    for row in rows:
        labels = [node for node in scoped if node['tag'] == 'span'
                  and any(owner is row for owner in node['parents']) and node['attrs'].get('class') == 'af_outputLabel']
        if len(labels) != 2:
            raise SourceFailure('dejt_admin_edition_row_unverified')
        label = ADMIN_LABEL.fullmatch(_caption(labels[1]))
        if label is None or str(int(label[3])) != court.removeprefix('trt'):
            continue
        stamp = datetime.strptime(_caption(labels[0]), '%d/%m/%Y').date()
        if stamp.year != int(label[2]):
            raise SourceFailure('dejt_admin_edition_year_unverified')
        matches.append({'number': label[1], 'year': int(label[2]), 'disclosed_on': stamp.isoformat()})
    if len(matches) != 1:
        raise SourceFailure('dejt_admin_edition_unverified')
    edition = matches[0]
    if not window[0] <= date.fromisoformat(edition['disclosed_on']) <= window[1]:
        raise SourceFailure('dejt_admin_default_date_outside_requested_window')
    return edition


def scan_dejt(home, window, fetch, court):
    """Return one exact publicly listed administrative issue and its index provenance."""
    publisher = _publisher_route(home, fetch)
    listing = _admin_link(publisher)
    response = fetch(listing, parent=publisher.url)
    if response.url != listing:
        raise SourceFailure('dejt_admin_listing_redirect_unverified')
    edition = admin_edition(response, court, window)
    return {'kind': 'dejt_administrative_edition_index', 'status': 'available', 'court': court,
            'date_basis': 'disclosure_date', 'edition': edition, 'url': listing, 'listing_urls': [listing],
            'sha256': digest(response.raw), 'window': [day.isoformat() for day in window]}
