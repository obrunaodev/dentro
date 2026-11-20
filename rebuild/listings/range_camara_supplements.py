"""Check the Chamber's published supplement controls for exact disclosure dates."""
from datetime import timedelta
from urllib.parse import urlencode

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _caption, _one
from rebuild.listings.range_camara_journal import DAY_PATH, ENTRY, ORIGIN, _primary
from rebuild.listings.range_http import SourceFailure


FORM_URL = ORIGIN + '/diarios.asp?selCodColecaoCsv=D'
KIND = 'camara_journal_supplement_inventory'
ABSENCE = ('documento nao encontrado no banco de dados. verifique no calendario '
           'da respectiva colecao se existe documento na data pesquisada.')


def controls(response):
    """Require all exact public volume options and the Chamber's linked request action."""
    reader = read_archive_html(response)
    form = _one(reader, 'form#frm_dcd')
    collection = _one(reader, 'select#selCodColecaoCsv', form)
    volume = _one(reader, 'select#txSuplemento', form)
    options = _nodes(reader, _selector('option'), volume)
    expected = [('', '---'), ('1', 'suplemento')] + [(str(i), 'suplemento - ' + chr(ord('a') + i - 2))
                                                    for i in range(2, 27)]
    actual = [(node['attrs'].get('value'), normalized(_caption(node))) for node in options]
    book = _one(reader, 'option[value=D]', collection)
    if (response.url != FORM_URL or form['attrs'].get('method', '').casefold() != 'post'
            or form['attrs'].get('action') or volume['attrs'].get('name') != 'txSuplemento'
            or collection['attrs'].get('name') != 'selCodColecaoCsv' or 'selected' not in book['attrs']
            or normalized(_caption(book)) != 'diarios da camara dos deputados' or actual != expected
            or not _nodes(reader, _selector('input[name=Datain]'), form) or b'f.action = "dc_20b.asp";' not in response.raw):
        raise SourceFailure('camara_journal_supplement_controls_unqualified')
    return tuple(int(value) for value, _ in actual if value)


def _missing(response, url):
    if response.url != url:
        return False
    reader = read_archive_html(response)
    body = _one(reader, 'body')
    paragraphs = _nodes(reader, _selector('p'), body)
    if len(paragraphs) != 1 or normalized(_caption(paragraphs[0])) != ABSENCE:
        return False
    links = _nodes(reader, _selector('a[href]'), paragraphs[0])
    return len(links) == 1 and _url(links[0], response.url) == ENTRY


def _scan_day(form, day, volumes, fetch, result):
    requested = day.isoformat()
    listing = {'kind': KIND, 'scope': 'Diário da Câmara dos Deputados supplemental volumes',
               'date': requested, 'url': form.url, 'sha256': digest(form.raw), 'edition_count': 0, 'volumes': []}
    result['archive_coverage'].append(listing)
    for number in volumes:
        params = {'selCodColecaoCsv': 'D', 'Datain': f'{day.day}/{day.month}/{day.year}', 'txSuplemento': str(number)}
        url = ORIGIN + DAY_PATH + '?' + urlencode(params)
        try:
            response = fetch(url, parent=form.url)
            if _missing(response, url):
                listing['volumes'].append({'volume': number, 'state': 'absent', 'url': url, 'sha256': digest(response.raw)})
                continue
            edition = _primary(response, day, supplement=number)
            result['editions'].append(edition)
            listing['edition_count'] += 1
            listing['volumes'].append({'volume': number, 'state': 'listed', 'url': url, 'viewer': response.url,
                                       'sha256': digest(response.raw)})
        except (ValueError, OSError) as error:
            result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'date': requested,
                                   'url': url, 'volume': number})


def scan_camara_supplements(window, fetch, profile, result):
    """Check each date in a daily overlap and retain uncertainty per unresolved volume."""
    span = (window[1] - window[0]).days + 1
    # The publisher requires 26 individual volume requests per day, shared
    # with other channels under the enclosing fetcher's request budget.
    if not 1 <= span <= 2:
        result['gaps'].append({'kind': KIND, 'reason': 'camara_journal_supplement_window_out_of_budget',
                               'url': FORM_URL, 'window': [day.isoformat() for day in window]})
        return
    try:
        parent, form_url, _ = profile['navigation']
        if form_url != FORM_URL:
            raise SourceFailure('camara_journal_supplement_route_unqualified')
        form = fetch(form_url, parent=parent)
        volumes = controls(form)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'date': window[0].isoformat(), 'url': FORM_URL})
        return
    for offset in range(span):
        _scan_day(form, window[0] + timedelta(days=offset), volumes, fetch, result)
