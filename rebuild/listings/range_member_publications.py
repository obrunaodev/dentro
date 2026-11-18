"""Qualify a reviewed, newest-first member publication index from its bounded HTML."""
from datetime import date
import re
from urllib.parse import urlencode, urlsplit

from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _by_row, _in_scope, _nodes, _selector, _url, read_archive_html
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


def _date_filter_rows(response, rule, fields):
    reader = read_archive_html(response)
    view = _one(_nodes(reader, _selector(rule['view'])), 'date_filter_view')
    if rule['view_class'] not in view['attrs'].get('class', '').split():
        raise SourceFailure('member_publication_date_filter_view_unrecognized')
    form = _one(_nodes(reader, _selector('form.views-exposed-form'), view), 'date_filter_form')
    controls = _nodes(reader, _selector('input[type=date]'), form)
    values = {node['attrs'].get('name'): node['attrs'].get('value') for node in controls}
    if (form['attrs'].get('action') != urlsplit(rule['url']).path or form['attrs'].get('method') != 'get'
            or len(controls) != len(fields) or values != fields):
        raise SourceFailure('member_publication_date_filter_unacknowledged')
    for select in _nodes(reader, _selector('select'), form):
        choice = _one(_nodes(reader, _selector('option[selected]'), select), 'date_filter_choice')
        if choice['attrs'].get('value') != 'All':
            raise SourceFailure('member_publication_date_filter_restricted')
    if any(node['attrs'].get('value') for node in _nodes(reader, _selector('input'), form)
           if node['attrs'].get('type') in ('text', 'search', 'number')):
        raise SourceFailure('member_publication_date_filter_restricted')
    content, empty, footer = [_nodes(reader, _selector('div.view-' + label), view)
                              for label in ('content', 'empty', 'footer')]
    if _nodes(reader, _selector('a[rel=next]'), view) or _nodes(reader, _selector('ul.pager'), view):
        raise SourceFailure('member_publication_date_filter_paged')
    if len(empty) == 1 and not content and not footer and ' '.join(''.join(empty[0]['text']).split()) == 'Não há resultado para a pesquisa.':
        return 0
    links = {_url(link, response.url) for link in _nodes(reader, _selector('a[href]'), _one(content, 'date_filter_rows'))}
    count = re.fullmatch(r'Nº de Publicações: (\d+)', ''.join(_one(footer, 'date_filter_count')['text']).strip())
    if empty or not count or int(count[1]) != len(links) or not links or any(
            not _in_scope(url, rule['publication_scope']) for url in links):
        raise SourceFailure('member_publication_date_filter_results_unverified')
    return len(links)


def filtered_member_index(home, window, fetch, rule):
    """Verify a member's linked date-filter view and preserve both publisher responses."""
    reader = read_archive_html(home)
    index = rule['url']
    targets = set()
    for link in reader.links:
        try:
            targets.add(_url(link, home.url))
        except ValueError:
            continue
    if index not in targets or urlsplit(index).hostname != urlsplit(home.url).hostname:
        raise SourceFailure('member_publication_date_filter_link_unverified')
    baseline = fetch(index, parent=home.url)
    if baseline.url != index:
        raise SourceFailure('member_publication_date_filter_redirected')
    fields = dict.fromkeys(rule['fields'], '')
    baseline_count = _date_filter_rows(baseline, rule, fields)
    if not baseline_count:
        raise SourceFailure('member_publication_date_filter_baseline_empty')
    fields = {key: value.isoformat() for key, value in zip(fields, window, strict=True)}
    query = index + '?' + urlencode(fields)
    response = fetch(query, parent=baseline.url)
    if response.url != query:
        raise SourceFailure('member_publication_date_filter_redirected')
    return {'kind': 'member_publication_date_filter', 'state': 'qualified', 'url': index,
            'source_url': home.url, 'sha256': digest(baseline.raw), 'rows': baseline_count,
            'query_url': query, 'query_sha256': digest(response.raw), 'query_rows': _date_filter_rows(response, rule, fields)}
