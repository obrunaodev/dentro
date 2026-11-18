"""Qualify a reviewed, newest-first member publication index from its bounded HTML."""
from datetime import date
import re

from rebuild.listings.range_archive import _by_row, _in_scope, _nodes, _selector, _url
from rebuild.listings.range_http import SourceFailure


def _one(group, detail):
    if len(group) != 1:
        raise SourceFailure('member_publication_' + detail + '_ambiguous')
    return group[0]


def _date(stamp, style):
    if style == 'machine':
        if {'datetime', 'content', 'itemprop'} & stamp['ambiguous_attrs']:
            raise SourceFailure('member_publication_date_unqualified')
        raw = stamp['attrs'].get('datetime') or stamp['attrs'].get('content')
        if stamp['attrs'].get('itemprop') == 'datePublished' and raw and re.fullmatch(
                r'\d{4}-\d{2}-\d{2}(?:[T ][\d:.+-]+Z?)?', raw):
            return date.fromisoformat(raw[:10]).isoformat()
    elif style == 'display':
        matches = re.findall(r'\b(\d{2})/(\d{2})/(\d{4})\b', ' '.join(stamp['text']))
        day, month, year = _one(matches, 'date')
        return date(int(year), int(month), int(day)).isoformat()
    raise SourceFailure('member_publication_date_unqualified')


def _publication(stamps, links, titles, url, rule):
    published = _date(_one(stamps, 'date'), rule['date_style'])
    link = _one(links, 'link')
    target = _url(link, url)
    caption = ' '.join(' '.join(_one(titles, 'title')['text']).split())
    if not caption or target == url or not _in_scope(target, rule['publication_scope']):
        raise SourceFailure('member_publication_link_unqualified')
    return {'url': target, 'listing_url': url, 'date': published, 'title': caption[:500],
            'kind': 'institution_archive_lead', 'date_origin': 'reviewed_member_index'}


def publication_index(reader, url, window, rule):
    """Return exact leads even when the reviewed index cannot prove the entire window."""
    result = {'url': url, 'date_bounds': None, 'state': 'unqualified', 'rows': 0}
    try:
        containers = _nodes(reader, _selector(rule['container']))
        if 'container_marker' in rule:
            marker = _selector(rule['container_marker'])
            containers = [node for node in containers if _nodes(reader, marker, node)]
        container = _one(containers, 'container')
        rows = _nodes(reader, _selector(rule['rows']), container)
        if not 1 <= len(rows) <= 2000:
            raise SourceFailure('member_publication_inventory_unqualified')
    except ValueError as error:
        return {**result, 'reason': str(error)}, []
    groups = [_by_row(reader, _selector(rule[key]), rows) for key in ('date', 'link', 'title')]
    publications, failures = [], []
    for row in rows:
        try:
            publications.append(_publication(*(group[id(row)] for group in groups), url, rule))
        except ValueError as error:
            failures.append(str(error))
    stamps = [item['date'] for item in publications]
    lower, upper = (min(stamps), max(stamps)) if stamps else (None, None)
    result.update(rows=len(rows), date_bounds=[lower, upper] if stamps else None)
    start, end = (day.isoformat() for day in window)
    if failures:
        result.update(reason=failures[0], invalid_rows=len(failures))
    elif stamps != sorted(stamps, reverse=True) or len({r['url'] for r in publications}) != len(stamps):
        result['reason'] = 'member_publication_order_or_identity_unverified'
    # A recent listing may cut through all editions of its oldest date. Observe a date on either side.
    elif not lower < start <= end < upper:
        result['reason'] = 'member_publication_window_unbounded'
    else:
        result['state'] = 'qualified'
    return result, [item for item in publications if start <= item['date'] <= end]
