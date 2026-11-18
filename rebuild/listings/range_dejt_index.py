"""Read the publicly linked DEJT administrative edition index for a verified court."""
from datetime import date, datetime
import re
from urllib.parse import parse_qs, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _one
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE, SourceFailure


DEJT_ROOT = 'https://dejt.jt.jus.br/dejt/'
ADMIN_PATH = '/dejt/f/n/diariocon'
ADMIN_LABEL = re.compile(r'edicao (\d{1,9})/(20\d\d) - caderno do trt da (\d{1,2})ª regiao - administrativo')
NOTICES_PATH = '/dejt/f/n/ocorrencias'
DAILY_MIRROR = 'https://diario.jt.jus.br/cadernos/dejt.html'
MONTHS = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho', 'agosto',
          'setembro', 'outubro', 'novembro', 'dezembro')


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


def _mirror(publisher, fetch):
    notices = canonical_url(NOTICES_PATH, publisher.url)
    if _targets(publisher, lambda node: _caption(node) == 'ocorrencias') != {notices}:
        raise SourceFailure('dejt_notices_link_unverified')
    response = fetch(notices, parent=publisher.url)
    if response.url != notices or DAILY_MIRROR not in _targets(response, lambda node: _caption(node) == DAILY_MIRROR):
        raise SourceFailure('dejt_contingency_link_unverified')
    fetch.hosts = fetch.hosts | {urlsplit(DAILY_MIRROR).hostname}
    response = fetch(DAILY_MIRROR, parent=response.url)
    if response.url != DAILY_MIRROR:
        raise SourceFailure('dejt_contingency_redirect_unverified')
    return response


def _mirror_pdf(response, court, edition):
    reader = read_archive_html(response)
    stamp = date.fromisoformat(edition['disclosed_on']).strftime('%d/%m/%Y')
    heading = _one(reader, 'div#tituloPagina')
    labels = [_caption(node) for node in _nodes(reader, _selector('div.titulo'), heading)]
    section = _one(reader, 'div#feriadoSel')
    legend = _one(reader, 'legend.plc-fieldset-legend', section)
    if (labels != ['diario eletronico da justica do trabalho', stamp]
            or _caption(legend) != f'cadernos do dia {stamp}'):
        raise SourceFailure('dejt_contingency_day_unverified')
    table = _one(reader, 'table.tabelaSelecao', section)
    region = court.removeprefix('trt')
    prefix = f'caderno do trt da {region}ª regiao - administrativo'
    matches = []
    for row in _nodes(reader, _selector('tr'), table):
        cells = _nodes(reader, _selector('td.campo'), row)
        if cells and _caption(cells[0]).startswith(prefix):
            if len(cells) != 2 or _caption(cells[0]) != f"{prefix} - edicao {edition['number']}/{edition['year']}":
                raise SourceFailure('dejt_contingency_edition_unverified')
            link = _one(reader, 'a[href]', cells[1])
            expected = canonical_url(f'Diario_A_{int(region):02d}.pdf', response.url)
            if _caption(link) != 'baixar' or _url(link, response.url) != expected:
                raise SourceFailure('dejt_contingency_pdf_link_unverified')
            matches.append(expected)
    if len(matches) != 1:
        raise SourceFailure('dejt_contingency_edition_unverified')
    return matches[0]


def _pdf_cover(text, court, edition):
    heading = normalized(text[:1800])
    region = court.removeprefix('trt')
    if (not heading.startswith(f'caderno administrativo tribunal regional do trabalho da {region}ª regiao ')
            or 'diario eletronico da justica do trabalho' not in heading
            or re.search(rf"\bn[ºo]\s*{edition['number']}/{edition['year']}\b", heading) is None):
        raise SourceFailure('dejt_pdf_court_or_edition_unverified')
    day = date.fromisoformat(edition['disclosed_on'])
    if not re.search(rf'\bdata da disponibilizacao:\s*[a-z]+(?:-feira)?,\s*0?{day.day} de '
                     rf'{MONTHS[day.month - 1]} de {day.year}\b', heading):
        raise SourceFailure('dejt_pdf_disclosure_day_unverified')


def scan_dejt_body(publisher, index, fetch, deadline):
    """Bind the official contingency copy to the exact issue and disclosure date in the DEJT index."""
    mirror = _mirror(publisher, fetch)
    court, edition = index['court'], index['edition']
    url = _mirror_pdf(mirror, court, edition)
    response = fetch(url, parent=mirror.url, limit=MAX_RESPONSE)
    if response.url != url or response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
        raise SourceFailure('dejt_contingency_pdf_response_unverified')
    _pdf_cover(_pdf_text(response.raw, deadline)[0], court, edition)
    return {'id': digest(f"dejt:{court}:{edition['number']}/{edition['year']}".encode()), 'url': mirror.url,
            'date': edition['disclosed_on'], 'date_basis': index['date_basis'],
            'title': f"DEJT {court.upper()} Administrativo {edition['number']}/{edition['year']}",
            'pdf_url': url, 'pdf_final_url': url, 'pdf_sha256': digest(response.raw)}


def scan_dejt(home, window, fetch, court):
    """Return one exact publicly listed administrative issue and its index provenance."""
    publisher = _publisher_route(home, fetch)
    listing = _admin_link(publisher)
    response = fetch(listing, parent=publisher.url)
    if response.url != listing:
        raise SourceFailure('dejt_admin_listing_redirect_unverified')
    edition = admin_edition(response, court, window)
    return publisher, {'kind': 'dejt_administrative_edition_index', 'status': 'available', 'court': court,
            'date_basis': 'disclosure_date', 'edition': edition, 'url': listing, 'listing_urls': [listing],
            'sha256': digest(response.raw), 'window': [day.isoformat() for day in window]}
