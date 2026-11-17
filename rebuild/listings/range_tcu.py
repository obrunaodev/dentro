"""Read TCU public e-Diário issues published on each requested date."""
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_archive import _nav_target, _navigate, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import Scripts, _caption, _edition_record, _one, scan_exact_days
from rebuild.listings.range_http import SourceFailure


TCU_LEGACY = 'https://www.tcu.gov.br/'
TCU_PORTAL = 'https://portal.tcu.gov.br/'
BTCU = TCU_PORTAL + 'btcu'
FILTERS = ('dataPublicacaoInicial', 'dataPublicacaoFinal')
EMPTY = 'Nenhum resultado encontrado.'


def _tcu_entry(root, fetch):
    roster = {'container': 'table', 'link': 'a[href]', 'scope': TCU_LEGACY,
              'caption': 'Tribunal de Contas da União'}
    origin = fetch(root)
    url = _nav_target(origin, roster)
    try:
        legacy = fetch(url, parent=origin.url)
    except SourceFailure as error:
        if str(error) not in ('transport_TimeoutError', 'response_deadline'):
            raise
        legacy = fetch(url, parent=origin.url, timeout=25)
    # The directory names the legacy host. It now serves a fixed client-side redirect.
    destinations = re.findall(rb"document[.]location[.]href\s*=\s*['\"]([^'\"]+)['\"]", legacy.raw)
    if legacy.url != TCU_LEGACY or len(destinations) != 1 or canonical_url(destinations[0].decode('ascii')) != TCU_PORTAL:
        raise SourceFailure('tcu_portal_redirect_unqualified')
    return _navigate(fetch(TCU_PORTAL, parent=legacy.url), [BTCU], fetch)


def _tcu_filter_script(entry, fetch):
    candidates = sorted(path for path in Scripts(entry.raw).links
                        if re.fullmatch(r'/_next/static/chunks/[A-Za-z0-9_.~-]+[.]js', path))
    if not 1 <= len(candidates) <= 16 or entry.url != BTCU:
        raise SourceFailure('tcu_bulletin_filter_scripts_unqualified')
    for path in candidates:
        url = canonical_url(path, entry.url)
        try:
            script = fetch(url, parent=entry.url, limit=1024 * 1024)
        except (ValueError, OSError):
            continue
        if script.url == url and all(f'.set("{name}",'.encode() in script.raw for name in FILTERS):
            return script
    raise SourceFailure('tcu_bulletin_date_filter_undeclared')


def _tcu_edition(reader, row, response, day):
    cells = _nodes(reader, _selector('td'), row)
    if len(cells) != 4 or _caption(cells[2]) != day.strftime('%d/%m/%Y'):
        raise SourceFailure('tcu_bulletin_row_date_mismatch')
    link = _one(reader, 'a[href]', cells[1])
    url = _url(link, response.url)
    parts = urlsplit(url)
    category, stamp = _caption(cells[0]), _caption(link)
    if (parts.hostname != 'btcu.apps.tcu.gov.br' or parts.query
            or not re.fullmatch(r'/api/obterDocumentoPdf/[0-9]{1,20}', parts.path)
            or not 1 <= len(category) <= 100 or not re.fullmatch(rf'[0-9]+/{day.year}', stamp)):
        raise SourceFailure('tcu_bulletin_pdf_unqualified')
    return _edition_record(day, response.url, url, f'{category} {stamp}')


def _tcu_editions(response, day):
    reader = read_archive_html(response)
    article = _one(reader, 'article')
    for name in ('startDate', 'endDate'):
        field = _one(reader, f'input#{name}', article)['attrs']
        if field.get('type') != 'date' or field.get('value') != day.isoformat():
            raise SourceFailure('tcu_bulletin_date_filter_mismatch')
    tables = _nodes(reader, _selector('table[data-slot=table]'), article)
    empty = _caption(article).count(EMPTY)
    if not tables and empty == 1:
        return []
    if len(tables) != 1 or empty:
        raise SourceFailure('tcu_bulletin_listing_unqualified')
    table = tables[0]
    headings = [_caption(node) for node in _nodes(reader, _selector('th'), table)]
    if headings != ['Caderno', 'Edição Nº', 'Data de Publicação', 'Assunto']:
        raise SourceFailure('tcu_bulletin_table_unqualified')
    body = _one(reader, 'tbody', table)
    rows = _nodes(reader, _selector('tr'), body)
    page = _one(reader, 'input#header', article)['attrs']
    count = f'1 - {len(rows)} de {len(rows)}'
    if (not 1 <= len(rows) <= 50 or any(page.get(key) != '1' for key in ('min', 'max', 'value'))
            or count not in [_caption(node) for node in _nodes(reader, _selector('p'), article)]):
        raise SourceFailure('tcu_bulletin_pagination_incomplete')
    return [_tcu_edition(reader, row, response, day) for row in rows]


def scan_tcu(root, window, fetch, profile):
    """Follow the TCE-MG roster to the TCU public e-Diário date filter and PDFs."""
    entry = _tcu_entry(root, fetch)
    script = _tcu_filter_script(entry, fetch)
    return scan_exact_days(window, fetch, script.url, profile['archive_scope'],
                           lambda day: BTCU + '?' + urlencode({name: day.isoformat() for name in FILTERS}),
                           _tcu_editions, kind='tcu_bulletin_calendar')
