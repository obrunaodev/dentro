"""Inventory dated TRF6 administrative notices from its official publication page."""
from datetime import datetime
import re

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_http import SourceFailure


HOME = 'https://portal.trf6.jus.br/'
PUBLICATIONS = HOME + 'institucional/publicacoes/'
NOTICES = PUBLICATIONS + 'editais/'
KIND = 'trf6_administrative_notice_index'
LIBRARY = re.compile(r'https://(?:portal|sistemas|www)[.]trf1[.]jus[.]br/dspace/handle/123/[1-9][0-9]{0,10}')


def _label(node):
    return ' '.join(' '.join(node['text']).split())


def _follow(response, caption, url, fetch):
    reader = read_archive_html(response)
    links = {_url(node, response.url) for node in reader.links if normalized(_label(node)) == caption}
    if url not in links:
        raise SourceFailure('trf6_notice_navigation_unverified')
    target = fetch(url, parent=response.url)
    if target.url != url:
        raise SourceFailure('trf6_notice_navigation_redirected')
    return target


def _notice_rows(response):
    reader = read_archive_html(response)
    figures = _nodes(reader, _selector('figure.wp-block-table'))
    tables = [_nodes(reader, _selector('tr'), figure) for figure in figures]
    candidates = [table for table in tables if table and
                  [normalized(_label(cell)) for cell in _nodes(reader, _selector('td'), table[0])]
                  == ['data da publicacao', 'ato']]
    if len(candidates) != 1 or not 2 <= len(candidates[0]) <= 2000:
        raise SourceFailure('trf6_notice_table_unverified')
    rows, failures = [], 0
    for row in candidates[0][1:]:
        try:
            rows.append(_notice(reader, row, response.url))
        except ValueError:
            failures += 1
    return rows, failures


def _notice(reader, row, listing):
    cells = _nodes(reader, _selector('td'), row)
    if len(cells) != 2:
        raise SourceFailure('trf6_notice_row_unverified')
    day = datetime.strptime(_label(cells[0]), '%d/%m/%Y').date().isoformat()
    links = _nodes(reader, _selector('a[href]'), cells[1])
    targets = {_url(link, listing) for link in links}
    if len(targets) != 1:
        raise SourceFailure('trf6_notice_link_unverified')
    url, caption = targets.pop(), ' '.join(_label(link) for link in links)
    if LIBRARY.fullmatch(url) is None or not caption:
        raise SourceFailure('trf6_notice_archive_link_unverified')
    return {'kind': 'institution_archive_lead', 'date_origin': KIND, 'url': url, 'listing_url': listing,
            'date': day, 'title': caption[:500]}


def scan_trf6_notices(home, window, fetch, result):
    """Follow the court's service charter and retain the date-bounded notice listing."""
    if home.url != HOME:
        return
    try:
        charter = _follow(home, 'carta de servicos', HOME + 'carta-de-servicos-trf6/', fetch)
        publications = _follow(charter, 'publicacoes', PUBLICATIONS, fetch)
        listing = _follow(publications, 'atos administrativos editais', NOTICES, fetch)
        rows, failures = _notice_rows(listing)
        stamps = [row['date'] for row in rows]
        if not stamps:
            raise SourceFailure('trf6_notice_table_empty_unverified')
        start, end = (day.isoformat() for day in window)
        ordered = stamps == sorted(stamps, reverse=True)
        unique = {(row['url'], row['date']): row for row in rows}
        bounded = not failures and ordered and len(unique) == len(rows) and min(stamps) < start <= end < max(stamps)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': NOTICES})
        return
    result['archive_coverage'].append({'kind': KIND, 'url': listing.url, 'listing_urls': [listing.url],
                                       'sha256': digest(listing.raw), 'rows': len(rows), 'unqualified_rows': failures,
                                       'date_bounds': [min(stamps), max(stamps)], 'status': 'qualified' if bounded else 'partial'})
    result['publications'].extend(row for row in unique.values() if start <= row['date'] <= end)
    if not bounded:
        result['gaps'].append({'kind': KIND, 'reason': 'trf6_notice_publication_window_unqualified', 'url': listing.url})
