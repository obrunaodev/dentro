"""Collect the publisher's rolling administrative HTML consultation copies."""
from datetime import date
import re
from urllib.parse import urlencode

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_http import MIB, SourceFailure


ADMIN = '2inst|adm'
DATE_OPTION = re.compile(r'(\d{2})/(\d{2})/(\d{4}) - \S+')


def _descendants(reader, parent, tag):
    return [node for node in reader.nodes if node['tag'] == tag and any(owner is parent for owner in node['parents'])]


def _page(fetch, url, parent):
    response = fetch(url, parent=parent, limit=3 * MIB)
    if (response.url != url or response.status != 200 or not response.headers.get('content-type', '').lower().startswith('text/html')
            or not response.raw.rstrip().lower().endswith(b'</html>')):
        raise SourceFailure('tjmg_consultation_unexpected_response')
    return response, read_archive_html(response)


def _form_options(reader, url):
    forms = [node for node in reader.nodes if node['tag'] == 'form' and node['attrs'].get('name') == 'pesquisa']
    if len(forms) != 1:
        raise SourceFailure('tjmg_consultation_search_form_unverified')
    form = forms[0]
    if (form['attrs'].get('method', '').lower() != 'get'
            or canonical_url(form['attrs'].get('action'), url) != url.partition('?')[0]):
        raise SourceFailure('tjmg_consultation_search_form_unverified')
    selects = _descendants(reader, form, 'select')
    if sorted(node['attrs'].get('name', '') for node in selects) != ['completa', 'dia']:
        raise SourceFailure('tjmg_consultation_search_fields_unverified')
    return {node['attrs']['name']: _descendants(reader, node, 'option') for node in selects}


def _dates(options):
    found = {}
    for option in options:
        text = ' '.join(''.join(option['text']).split())
        match = DATE_OPTION.fullmatch(text)
        if match is None:
            raise SourceFailure('tjmg_consultation_date_option_unverified')
        day, month, year = match.groups()
        stamp, value = date.fromisoformat(f'{year}-{month}-{day}').isoformat(), day + month
        if option['attrs'].get('value') != value or stamp in found or value in found.values():
            raise SourceFailure('tjmg_consultation_date_option_unverified')
        found[stamp] = value
    return found


def _require_day_body(reader, options, stamp, value):
    for field, expected in (('dia', value), ('completa', ADMIN)):
        selected = [node for node in options[field] if 'selected' in node['attrs']]
        if len(selected) != 1 or selected[0]['attrs'].get('value') != expected:
            raise SourceFailure('tjmg_consultation_selected_scope_unverified')
    if _dates(options['dia']).get(stamp) != value:
        raise SourceFailure('tjmg_consultation_selected_scope_unverified')
    bodies = [node for node in reader.nodes if node['tag'] == 'div'
              and node['attrs'].get('class') == 'corpo' and node['attrs'].get('align') == 'justify']
    if len(bodies) != 1:
        raise SourceFailure('tjmg_consultation_body_missing')
    paragraphs = [node for node in _descendants(reader, bodies[0], 'p') if node['parents'][-1] is bodies[0]]
    header = [normalized(''.join(node['text'])) for node in paragraphs[:4]]
    # The form uses a yearless query value, so the edition's own header must repeat the full date.
    if (len(header) != 4 or header[0] != 'presidencia' or header[2] != date.fromisoformat(stamp).strftime('%d/%m/%Y')
            or not header[3]):
        raise SourceFailure('tjmg_consultation_body_date_unverified')


def _read_consultation(fetch, journal, url, window, result):
    expected = {stamp for item in result['archive_coverage'] if item.get('caderno') == 'administrativo'
                for stamp in item['edition_dates']}
    if not expected:
        return
    _, reader = _page(fetch, url, journal)
    options = _form_options(reader, url)
    if [normalized(''.join(node['text'])) for node in options['completa'] if node['attrs'].get('value') == ADMIN] != ['administrativo']:
        raise SourceFailure('tjmg_consultation_administrative_scope_unverified')
    available, pages = _dates(options['dia']), []
    for stamp in sorted(expected):
        target = url
        try:
            if stamp not in available:
                raise SourceFailure('tjmg_consultation_edition_date_unavailable')
            value = available[stamp]
            target += '?' + urlencode({'dia': value, 'completa': ADMIN})
            response, page = _page(fetch, target, url)
            _require_day_body(page, _form_options(page, target), stamp, value)
            pages.append({'date': stamp, 'url': target, 'sha256': digest(response.raw)})
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': target, 'date': stamp, 'kind': 'html_consultation',
                                   'caderno': 'administrativo'})
    result['archive_coverage'].append({'kind': 'official_gazette_html_consultation',
                                       'status': 'available' if len(pages) == len(expected) else 'partial',
                                       'url': url, 'listing_urls': [url], 'caderno': 'administrativo',
                                       'window': [day.isoformat() for day in window], 'date_basis': 'edition_date',
                                       'edition_dates': [page['date'] for page in pages], 'pages': pages})
