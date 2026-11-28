"""Read the DPMG publication search and the TCESP disclosure calendar."""
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE, MIB, SourceFailure


DPMG_HOME = 'https://defensoria.mg.def.br/'
DPMG_LANDING = DPMG_HOME + 'diario_oficial/'
DPMG_ORIGIN = 'https://gerais.defensoria.mg.def.br'
DPMG_APP = DPMG_ORIGIN + '/publico/diarioeletronico/'
DPMG_SCRIPT = DPMG_APP + 'js/app.js'
DPMG_API = '/projeto-externo/service/dodp_externo/pesquisa-dados-dodp/'
DPMG_FILE = r'/file-dodp/service/download/DODP/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/publico'
TCESP_HOME = 'https://www.tce.sp.gov.br/'
TCESP_LANDING = TCESP_HOME + 'diariooficial'
TCESP_CALENDAR = 'https://doe.tce.sp.gov.br/'
TCESP_DAY_ROUTE = TCESP_CALENDAR + 'json/file/'
DPMG_KIND = 'dpmg_publication_calendar'
TCESP_KIND = 'tcesp_disclosure_calendar'
MAX_DAYS = 31


def read_member_html(response):
    """Ignore malformed bytes confined to scripts on the DPMG homepage."""
    try:
        return read_archive_html(response)
    except UnicodeDecodeError:
        if response.url != DPMG_HOME:
            raise
        # DPMG emits isolated nonbreaking-space bytes inside embedded scripts.
        # Those scripts supply neither navigation links nor dated archive rows.
        clean = re.sub(br'(<script\b[^>]*>).*?(</script\s*>)', br'\1\2', response.raw, flags=re.I | re.S)
        return read_archive_html(replace(response, raw=clean))


def _linked(home, expected):
    for anchor in read_member_html(home).links:
        try:
            if _url(anchor, home.url) == expected:
                return
        except ValueError:
            continue
    raise SourceFailure('member_gazette_landing_link_unverified')


def _exact(fetch, url, parent, *, limit=3 * MIB):
    response = fetch(url, parent=parent, limit=limit)
    if response.url != url:
        raise SourceFailure('member_gazette_redirect_unverified')
    return response


def _dpmg_search(home, fetch):
    _linked(home, DPMG_LANDING)
    landing = _exact(fetch, DPMG_LANDING, home.url)
    frames = _nodes(read_archive_html(landing), _selector('iframe#iframeheight[src]'))
    if len(frames) != 1 or frames[0]['attrs']['src'] != DPMG_APP:
        raise SourceFailure('dpmg_publication_frame_unverified')
    fetch.hosts = fetch.hosts | {urlsplit(DPMG_APP).hostname}
    app = _exact(fetch, DPMG_APP, landing.url)
    preloads = _nodes(read_archive_html(app), _selector('link[as=script]'))
    if not any(canonical_url(node['attrs']['href'], app.url) == DPMG_SCRIPT
               for node in preloads if node['attrs'].get('href')):
        raise SourceFailure('dpmg_publication_script_unverified')
    script = _exact(fetch, DPMG_SCRIPT, app.url)
    if not all(marker in script.raw for marker in (DPMG_API.encode(), b'dataInicial:', b'dataFinal:')):
        raise SourceFailure('dpmg_publication_search_unverified')
    return script


def _dpmg_inventory(index, window):
    items = decode(index.raw)
    if not isinstance(items, list) or len(items) > 2 * MAX_DAYS:
        raise SourceFailure('dpmg_publication_response_unverified')
    rows, seen = defaultdict(list), set()
    for item in items:
        if (not isinstance(item, dict) or item.get('publicado') is not True
                or not isinstance(item.get('dataHoraPublicacao'), str)
                or not isinstance(item.get('urlDownload'), str) or not re.fullmatch(DPMG_FILE, item['urlDownload'])):
            raise SourceFailure('dpmg_publication_row_unverified')
        day = date.fromisoformat(item['dataHoraPublicacao'])
        if day.isoformat() != item['dataHoraPublicacao'] or not window[0] <= day <= window[1] or item['urlDownload'] in seen:
            raise SourceFailure('dpmg_publication_row_unverified')
        seen.add(item['urlDownload'])
        rows[day].append(DPMG_ORIGIN + item['urlDownload'])
    return rows


def _tcesp_calendar(home, fetch):
    _linked(home, TCESP_LANDING)
    fetch.hosts = fetch.hosts | {urlsplit(TCESP_CALENDAR).hostname}
    calendar = fetch(TCESP_LANDING, parent=home.url)
    if (calendar.url != TCESP_CALENDAR
            or len(_nodes(read_archive_html(calendar), _selector('div#sandbox-container'))) != 1
            or TCESP_DAY_ROUTE.encode() not in calendar.raw):
        raise SourceFailure('tcesp_calendar_unverified')
    return calendar


def _tcesp_inventory(index, day):
    items = decode(index.raw)
    if not isinstance(items, dict) or items.keys() != {'file'}:
        raise SourceFailure('tcesp_calendar_day_unverified')
    paths = items['file']
    if paths is None:
        return []
    if isinstance(paths, str):
        paths = [paths]
    route = rf'/pdf/{day:%Y/%m}/[a-z0-9_-]*{day.isoformat()}[a-z0-9_-]*\.pdf'
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 2
            or any(not isinstance(path, str) or not re.fullmatch(route, path) for path in paths)
            or len(set(paths)) != len(paths)):
        raise SourceFailure('tcesp_calendar_file_unverified')
    return [TCESP_CALENDAR.rstrip('/') + path for path in paths]


def _dpmg_header(head, day):
    masthead = re.search(r'circulacao irrestrita .{0,180}? n[ºo]\s*(\d+)', head)
    if (masthead is None or dates(masthead[0]) != {day.isoformat()}
            or 'diario oficial eletronico da defensoria publica do estado de minas gerais' not in head):
        raise SourceFailure('dpmg_publication_pdf_identity_unverified')
    return {'title': 'Diário Oficial Eletrônico da DPMG · nº ' + masthead[1]}


def _tcesp_header(head, day):
    masthead = re.search(r'diario oficial eletronico do tribunal de contas do estado de sao paulo'
                         r' [▪•] ([^▪•]{1,70}) [▪•] https://www[.]tce[.]sp[.]gov[.]br/diariooficial', head)
    stamps = re.search(r'data de disponibilizacao: ([^▪•]{1,100}) [▪•] data de publicacao: ([^.▪•]{1,100}?) sumario', head)
    if masthead is None or stamps is None or dates(stamps[1]) != {day.isoformat()}:
        raise SourceFailure('tcesp_disclosure_pdf_identity_unverified')
    published = dates(stamps[2])
    if len(published) != 1 or (published_on := published.pop()) < day.isoformat():
        raise SourceFailure('tcesp_publication_date_unverified')
    label = masthead[1].strip().replace('edicao', 'edição').replace('extraordinaria', 'extraordinária')
    return {'title': 'Diário Oficial Eletrônico do TCESP · ' + label, 'published_on': published_on}


def _edition(day, index, pdf_url, fetch, coverage, result, header):
    try:
        pdf = _exact(fetch, pdf_url, index.url, limit=MAX_RESPONSE)
        if pdf.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
            raise SourceFailure('member_gazette_response_not_pdf')
        first_page = normalized(_pdf_text(pdf.raw, fetch.deadline)[0][:7000])
        # Poppler preserves wide columns as spaces. Match the normalized masthead.
        verified = header(first_page, day)
        result['editions'].append({'id': digest(pdf.url.encode()), 'url': index.url, 'date': day.isoformat(),
                                   'date_basis': coverage['date_basis'], 'pdf_url': pdf.url, 'pdf_final_url': pdf.url,
                                   'pdf_sha256': digest(pdf.raw), **verified})
    except (ValueError, OSError) as error:
        coverage['status'] = 'partial'
        result['gaps'].append({'kind': coverage['kind'], 'reason': str(error)[:240],
                               'url': pdf_url, 'date': day.isoformat()})


def _record_day(coverage, index, day, urls, fetch, result, header):
    coverage['days'].append({'date': day.isoformat(), 'url': index.url,
                             'sha256': digest(index.raw), 'edition_urls': urls})
    for url in urls:
        _edition(day, index, url, fetch, coverage, result, header)


def _scan_dpmg(home, window, days, fetch, result, coverage):
    script = _dpmg_search(home, fetch)
    fields = dict(zip(('dataInicial', 'dataFinal'), (day.strftime('%d/%m/%Y') for day in window), strict=True))
    url = DPMG_ORIGIN + DPMG_API + '?' + urlencode(fields)
    index = _exact(fetch, url, script.url, limit=256 * 1024)
    inventory = _dpmg_inventory(index, window)
    coverage.update(url=index.url, sha256=digest(index.raw), source_url=script.url)
    for day in days:
        _record_day(coverage, index, day, inventory.get(day, []), fetch, result, _dpmg_header)


def _scan_tcesp(home, days, fetch, result, coverage):
    calendar = _tcesp_calendar(home, fetch)
    coverage.update(url=calendar.url, sha256=digest(calendar.raw))
    for day in days:
        url = TCESP_DAY_ROUTE + f'{day.year}/{day.month}/{day.day}'
        try:
            index = _exact(fetch, url, calendar.url, limit=16 * 1024)
            urls = _tcesp_inventory(index, day)
        except (ValueError, OSError) as error:
            coverage['status'] = 'partial'
            result['gaps'].append({'kind': TCESP_KIND, 'reason': str(error)[:240], 'url': url, 'date': day.isoformat()})
            continue
        _record_day(coverage, index, day, urls, fetch, result, _tcesp_header)


def scan_member_gazette(home, window, fetch, result):
    """Observe linked DPMG and TCESP edition windows under their original date semantics."""
    if home.url not in (DPMG_HOME, TCESP_HOME):
        return
    dpmg = home.url == DPMG_HOME
    kind = DPMG_KIND if dpmg else TCESP_KIND
    date_basis = 'publication_date' if dpmg else 'disclosure_date'
    earliest = date(2022, 1, 1) if dpmg else date(2022, 12, 8)
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    span = (window[1] - window[0]).days + 1
    coverage = {'kind': kind, 'date_basis': date_basis, 'status': 'checked', 'days': []}
    try:
        if not 1 <= span <= MAX_DAYS or not earliest <= window[0] <= window[1] < today:
            raise SourceFailure('member_gazette_window_unqualified')
        days = [window[0] + timedelta(days=offset) for offset in range(span)]
        if dpmg:
            _scan_dpmg(home, window, days, fetch, result, coverage)
        else:
            _scan_tcesp(home, days, fetch, result, coverage)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': kind, 'reason': str(error)[:240], 'url': home.url})
        return
    result['archive_coverage'].append(coverage)
    if not dpmg:
        result['gaps'].append({'kind': kind, 'reason': 'tcesp_legal_publication_window_unverified', 'url': coverage['url']})
