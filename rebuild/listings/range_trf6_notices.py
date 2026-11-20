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
LEGACY_NOTICES = HOME + 'editais/'
KIND = 'trf6_administrative_notice_index'
LIBRARY_HOSTS = frozenset(f'{host}.trf1.jus.br' for host in ('portal', 'sistemas', 'www'))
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


def _notice_table(response, container):
    reader = read_archive_html(response)
    tables = [_nodes(reader, _selector('tr'), node) for node in _nodes(reader, _selector(container))]
    candidates = [table for table in tables if table and
                  [normalized(_label(cell)) for cell in _nodes(reader, _selector('td'), table[0])]
                  == ['data da publicacao', 'ato']]
    if len(candidates) != 1 or not 2 <= len(candidates[0]) <= 2000:
        raise SourceFailure('trf6_notice_table_unverified')
    return reader, candidates[0][1:]


def _day(stamp):
    parts = re.fullmatch(r'([0-9]{2}/[0-9]{2})/?([0-9]{4})', stamp)
    if parts is None:
        raise SourceFailure('trf6_notice_date_unverified')
    return datetime.strptime('/'.join(parts.groups()), '%d/%m/%Y').date().isoformat()


def _legacy_dates(fetch):
    # The prior publisher index can corroborate a blank date for the exact same notice.
    mirror = fetch(LEGACY_NOTICES, parent=HOME)
    if mirror.url != LEGACY_NOTICES:
        raise SourceFailure('trf6_legacy_notice_index_redirected')
    reader, table = _notice_table(mirror, 'table')
    dates = {}
    for row in table:
        cells = _nodes(reader, _selector('td'), row)
        try:
            key = _notice(reader, cells, mirror.url)
            day = _day(_label(cells[0]))
        except ValueError:
            if len(cells) == 2:
                for link in _nodes(reader, _selector('a[href]'), cells[1]):
                    # A malformed occurrence leaves the date of that document ambiguous.
                    try:
                        url = _url(link, mirror.url)
                    except ValueError:
                        continue
                    dates.setdefault(url, set()).add(None)
            continue
        dates.setdefault(key[0], set()).add((*key[1:], day))
    return dates, {'url': mirror.url, 'sha256': digest(mirror.raw), 'recovered_rows': 0}


def _reconcile_legacy(rows, pending, start, end, fetch, result):
    try:
        corroboration, evidence = _legacy_dates(fetch)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'url': LEGACY_NOTICES, 'reason': str(error)[:240]})
        return len(pending), None
    disagreements = []
    for url, (current_day, title, description) in rows.items():
        for legacy_row in corroboration.get(url, ()):
            if legacy_row is None:
                continue
            old_title, old_description, old_day = legacy_row
            if (title, description) == (old_title, old_description) and current_day != old_day and (
                    start <= current_day <= end or start <= old_day <= end):
                disagreements.append({'url': url, 'primary_date': current_day, 'corroborating_date': old_day})
    if disagreements:
        evidence['date_disagreements'] = sorted(disagreements, key=lambda item: (item['url'], item['corroborating_date']))
        result['gaps'].append({'kind': KIND, 'url': LEGACY_NOTICES, 'reason': 'trf6_legacy_notice_date_disagreement'})
    unresolved = len(pending)
    for url, title, description in sorted(pending):
        matches = corroboration.get(url, set())
        if len(matches) != 1 or None in matches:
            continue
        (legacy_title, legacy_description, day), = matches
        candidate = day, title, description
        if (title, description) != (legacy_title, legacy_description) or url in rows and rows[url] != candidate:
            continue
        rows.setdefault(url, candidate)
        unresolved -= 1
        evidence['recovered_rows'] += 1
    return unresolved + len(disagreements), evidence


def _notice_rows(response, start, end, fetch, result):
    reader, table = _notice_table(response, 'figure.wp-block-table')
    rows, conflicts, failures, pending = {}, set(), 0, set()
    dates = set()
    for row in table:
        cells = _nodes(reader, _selector('td'), row)
        day = None
        try:
            stamp = _label(cells[0]) if cells else ''
            if stamp:
                day = _day(stamp)
                dates.add(day)
            url, title, description = _notice(reader, cells, response.url)
        except ValueError:
            if day is None or start <= day <= end:
                failures += 1
            continue
        if day is None:
            pending.add((url, title, description))
            continue
        notice = day, title, description
        if url in rows and rows[url] != notice:
            conflicts.add(url)
        rows.setdefault(url, notice)
    pending_urls = {}
    for url, title, description in pending:
        if url in pending_urls and pending_urls[url] != (title, description):
            conflicts.add(url)
        pending_urls[url] = title, description
    rows = {url: row for url, row in rows.items() if url not in conflicts}
    pending = {notice for notice in pending if notice[0] not in conflicts}
    unresolved, legacy = _reconcile_legacy(rows, pending, start, end, fetch, result) if pending else (0, None)
    dates.update(day for day, _, _ in rows.values())
    return rows, dates, failures + len(conflicts) + unresolved, legacy


def _notice(reader, cells, listing):
    if len(cells) != 2:
        raise SourceFailure('trf6_notice_row_unverified')
    links = _nodes(reader, _selector('a[href]'), cells[1])
    targets = {_url(link, listing) for link in links}
    if len(targets) != 1:
        raise SourceFailure('trf6_notice_link_unverified')
    url, caption = targets.pop(), ' '.join(_label(link) for link in links)
    if LIBRARY.fullmatch(url) is None or not caption:
        raise SourceFailure('trf6_notice_archive_link_unverified')
    description = _label(cells[1]).removeprefix(caption).strip()
    return url, caption, description


def _v1_inventory(listing, start, end):
    # Old receipts recorded raw count and treated ordering as part of their qualification rule.
    reader, table = _notice_table(listing, 'figure.wp-block-table')
    dates, entries, invalid = [], {}, 0
    for row in table:
        cells = _nodes(reader, _selector('td'), row)
        try:
            url, title, _ = _notice(reader, cells, listing.url)
            day = datetime.strptime(_label(cells[0]), '%d/%m/%Y').date().isoformat()
        except ValueError:
            invalid += 1
            continue
        dates.append(day)
        entries[url, day] = title
    ordered = dates == sorted(dates, reverse=True) and len(entries) == len(dates)
    return dates, len(dates), invalid, ordered, (
        (url, day, title, '') for (url, day), title in entries.items() if start <= day <= end
    )


def scan_trf6_notices(home, window, fetch, result, *, inventory_version=2):
    """Follow the court's service charter and retain the date-bounded notice listing."""
    if home.url != HOME:
        return
    legacy = None
    try:
        charter = _follow(home, 'carta de servicos', HOME + 'carta-de-servicos-trf6/', fetch)
        publications = _follow(charter, 'publicacoes', PUBLICATIONS, fetch)
        listing = _follow(publications, 'atos administrativos editais', NOTICES, fetch)
        start, end = (day.isoformat() for day in window)
        if inventory_version == 1:
            stamps, count, failures, ordered, leads = _v1_inventory(listing, start, end)
        elif inventory_version == 2:
            rows, stamps, failures, legacy = _notice_rows(listing, start, end, fetch, result)
            count, ordered = len(rows), True
            leads = ((url, stamp, title, description) for url, (stamp, title, description) in rows.items()
                     if start <= stamp <= end)
        else:
            raise SourceFailure('trf6_notice_inventory_version_unverified')
        if not stamps:
            raise SourceFailure('trf6_notice_table_empty_unverified')
        bounded = not failures and ordered and min(stamps) < start <= end < max(stamps)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': NOTICES})
        return
    evidence = {'kind': KIND, 'url': listing.url, 'listing_urls': [listing.url], 'sha256': digest(listing.raw),
                'rows': count, 'unqualified_rows': failures, 'date_bounds': [min(stamps), max(stamps)],
                'status': 'qualified' if bounded else 'partial'}
    if inventory_version == 2:
        evidence['inventory_version'] = 2
    if legacy is not None:
        evidence['date_corroboration'] = legacy
    result['archive_coverage'].append(evidence)
    for url, stamp, title, description in leads:
        lead = {'kind': 'institution_archive_lead', 'date_origin': KIND, 'url': url, 'listing_url': listing.url,
                'date': stamp, 'title': title[:500]}
        if description:
            from rebuild.listings.range_trf6_staff import attach_staff_opening

            attach_staff_opening(home, lead, title, description, fetch, result)
        result['publications'].append(lead)
    if not bounded:
        result['gaps'].append({'kind': KIND, 'reason': 'trf6_notice_publication_window_unqualified', 'url': listing.url})
