"""Read the public TJMG DJe calendar and its administrative consultation copies."""
from datetime import date, datetime
from html.parser import HTMLParser
import re
from urllib.parse import urlencode, urljoin, urlsplit

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_tjmg_consultation import _read_consultation
from rebuild.listings.range_tjmg_recruitment import check_tjmg_gazette_documents, scan_tjmg_recruitment


DAY_LINK = re.compile(r"javascript:retornaValores\('(\d{2}/\d{2}/\d{4})'\)")
CADERNOS = {'administrativo': '2inst|adm', 'editais': 'tjmg|edital'}


class _Page(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.url = response.url
        self.links, self.forms, self.inputs, self.selected = [], [], {}, []
        self.text = []
        # The DJe legacy archive advertises ISO-8859-1, including its submit value.
        content_type = response.headers.get('content-type', '').lower()
        encoding = 'iso-8859-1' if 'iso-8859-1' in content_type else 'utf-8'
        self.feed(response.raw.decode(encoding))
        self.close()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'a' and values.get('href'):
            self.links.append(values['href'])
        elif tag == 'form':
            self.forms.append(values)
        elif tag == 'input' and values.get('name'):
            self.inputs[values['name']] = values.get('value')
        elif tag == 'option' and 'selected' in values:
            self.selected.append(values.get('value'))

    def handle_data(self, data):
        self.text.append(data.strip())

    def expect_link(self, target):
        for link in self.links:
            try:
                if canonical_url(link, self.url) == target:
                    return
            except ValueError:
                continue
        raise SourceFailure('tjmg_reviewed_archive_link_missing')


def _read(fetch, url, parent):
    response = fetch(url, parent=parent)
    if response.url != url or response.status != 200 or not response.raw:
        raise SourceFailure('tjmg_unexpected_archive_response')
    return _Page(response)


def _discover(homepage, fetch, profile):
    urls = [canonical_url(profile.get(key)) for key in ('landing_url', 'journal_url', 'date_url', 'month_url')]
    if any(urlsplit(url).hostname not in profile['hosts'] or urlsplit(url).query for url in urls):
        raise SourceFailure('tjmg_reviewed_archive_urls_required')
    landing, journal, day, month = urls
    _Page(homepage).expect_link(journal)
    journal_page = _read(fetch, journal, landing)
    journal_page.expect_link(day)
    daily = _read(fetch, day, journal)
    popups = re.findall(r"function\s+exibirDiarios\(\)\s*\{\s*window\.open\('([^']+)'", '\n'.join(daily.text))
    if ('javascript:exibirDiarios()' not in daily.links or len(popups) != 1
            or canonical_url(popups[0], day) != month):
        raise SourceFailure('tjmg_reviewed_calendar_window_missing')
    calendar = _read(fetch, month, day)
    forms = [form for form in calendar.forms if form.get('id') == 'DiarioMesAnoForm']
    if len(forms) != 1 or forms[0].get('method', '').lower() != 'get':
        raise SourceFailure('tjmg_public_calendar_form_changed')
    action = urlsplit(urljoin(month, forms[0].get('action') or ''))
    action_url = action._replace(path=action.path.split(';', 1)[0]).geturl()
    if action_url != month or calendar.inputs.get('lista') != 'Pesquisar Diários':
        raise SourceFailure('tjmg_public_calendar_form_changed')
    return month, day, 'captcha_text' in daily.inputs, journal_page


def _month_page(fetch, month_url, year, month, caderno):
    query = urlencode({'mes': month, 'ano': year, 'tipoDiario': caderno,
                       'lista': 'Pesquisar Diários'}, encoding='iso-8859-1')
    response = _read(fetch, month_url + '?' + query, month_url)
    if (response.inputs.get('ano') != str(year) or str(month) not in response.selected
            or caderno not in response.selected or 'Resultado da busca' not in response.text):
        raise SourceFailure('tjmg_calendar_selected_scope_unverified')
    days = set()
    for link in response.links:
        if not link.startswith('javascript:retornaValores'):
            continue
        found = DAY_LINK.fullmatch(link)
        if not found:
            raise SourceFailure('tjmg_calendar_edition_date_invalid')
        day = datetime.strptime(found[1], '%d/%m/%Y').date()
        if (day.year, day.month) != (year, month) or day in days:
            raise SourceFailure('tjmg_calendar_edition_date_unverified')
        days.add(day)
    if not days:
        raise SourceFailure('tjmg_calendar_empty_result_unqualified')
    return response.url, days


def _scan_calendars(fetch, month_url, window, result):
    start, end = window
    first, last = (start.year * 12 + start.month - 1), (end.year * 12 + end.month - 1)
    for name, value in CADERNOS.items():
        for month_index in range(first, last + 1):
            year, month = divmod(month_index, 12)
            query_month = month + 1
            try:
                url, days = _month_page(fetch, month_url, year, query_month, value)
            except (ValueError, OSError) as error:
                result['gaps'].append({'reason': str(error)[:240], 'url': month_url, 'caderno': name,
                                       'month': f'{year:04}-{query_month:02}'})
                continue
            result['archive_coverage'].append({'kind': 'official_gazette_edition_calendar', 'status': 'complete',
                                               'url': url, 'listing_urls': [url], 'caderno': name,
                                               'month': f'{year:04}-{query_month:02}',
                                               'window': [start.isoformat(), end.isoformat()],
                                               'date_basis': 'edition_date',
                                               'edition_dates': sorted(day.isoformat() for day in days
                                                                       if start <= day <= end)})


def scan_tjmg(root, window, fetch, *, profile):
    """Check DJe dates, available administrative copies and the linked recruitment index."""
    if (not isinstance(window, tuple) or len(window) != 2
            or any(type(day) is not date for day in window) or not 0 <= (window[1] - window[0]).days <= 365
            or not callable(fetch) or not isinstance(profile, dict) or not isinstance(profile.get('hosts'), list)):
        raise SourceFailure('tjmg_invalid_archive_scan')
    root = canonical_url(root)
    landing = canonical_url(profile.get('landing_url'))
    try:
        homepage = fetch(root)
    except SourceFailure as error:
        if str(error) != 'transport_TimeoutError':
            raise
        homepage = fetch(root, timeout=20)
    if homepage.url != landing or homepage.status != 200 or not homepage.raw:
        raise SourceFailure('tjmg_unexpected_archive_response')
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': []}
    if profile.get('recruitment_index'):
        try:
            scan_tjmg_recruitment(homepage, fetch, result, window)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': root, 'kind': 'tjmg_recruitment_index'})
    try:
        _scan_tjmg_journal(homepage, window, fetch, profile, result)
    except (ValueError, OSError) as error:
        if not profile.get('recruitment_index'):
            raise
        result['gaps'].append({'reason': str(error)[:240], 'url': root, 'kind': 'tjmg_journal'})
    if profile.get('recruitment_index'):
        check_tjmg_gazette_documents(fetch, result)
    return result


def _scan_tjmg_journal(homepage, window, fetch, profile, result):
    month_url, day_url, captcha, journal = _discover(homepage, fetch, profile)
    _scan_calendars(fetch, month_url, window, result)
    reason = 'tjmg_signed_pdf_captcha' if captcha else 'tjmg_signed_pdf_access_unqualified'
    result['gaps'].append({'reason': reason, 'url': day_url, 'kind': 'edition_body'})
    if 'html_archive_url' in profile:
        url = profile['html_archive_url']
        try:
            if canonical_url(url) != url or urlsplit(url).hostname not in profile['hosts'] or urlsplit(url).query:
                raise SourceFailure('tjmg_reviewed_consultation_url_required')
            journal.expect_link(url)
            _read_consultation(fetch, journal.url, url, window, result)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': journal.url, 'kind': 'html_consultation'})
