"""Read qualified institutional HTML archives with explicit date evidence."""
from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings.range_http import SourceFailure


MAX_ARCHIVES = 6
MAX_PAGES = 20
MAX_ROWS = 2000
SELECTOR = re.compile(r'([a-z][a-z0-9]*)?(#[\w-]+)?(\.[\w-]+)?(?:\[([\w-]+)(?:=([\w-]+))?\])?', re.ASCII)
REQUIRED = {'id', 'navigation', 'container', 'rows', 'date'}
OPTIONAL = {'links', 'pagination', 'end', 'empty', 'date_style', 'publication_scope'}
NAVIGATION = {'container', 'link', 'scope'}
NAVIGATION_OPTIONAL = {'container_id', 'caption', 'latest_year'}


class ArchiveHTML(ListingHTML):
    """Read relevant structural evidence while ignoring unrelated duplicate attributes."""

    def handle_starttag(self, tag, attrs):
        values, duplicate = {}, set()
        for name, value in attrs:
            if name in values and values[name] != (value or ''):
                duplicate.add(name)
            values.setdefault(name, value or '')
        # Discard ambiguous attributes instead of choosing one of two source URLs or dates.
        for name in duplicate:
            del values[name]
        count = len(self.nodes)
        super().handle_starttag(tag, list(values.items()))
        if len(self.nodes) > count:
            self.nodes[-1]['ambiguous_attrs'] = duplicate


def _selector(value):
    parsed = SELECTOR.fullmatch(value) if isinstance(value, str) and 0 < len(value) <= 80 else None
    if parsed is None or not any(parsed.groups()):
        raise ValueError('invalid_institution_archive_selector')
    tag, identifier, cls, attr, expected = parsed.groups()
    return tag, identifier[1:] if identifier else None, cls[1:] if cls else None, attr, expected


def validate_archives(profile):
    """Validate the reviewed selectors and bounded archive navigation before acquisition."""
    rules = profile['archives']
    if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_ARCHIVES:
        raise ValueError('bounded_institution_archives_required')
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or not REQUIRED <= set(rule) <= REQUIRED | OPTIONAL:
            raise ValueError('invalid_institution_archive_rule')
        identifier = rule['id']
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,60}', identifier) or identifier in seen:
            raise ValueError('unique_institution_archive_id_required')
        seen.add(identifier)
        navigation = rule['navigation']
        if not isinstance(navigation, list) or len(navigation) > 6:
            raise ValueError('invalid_institution_archive_navigation')
        for step in navigation:
            _validate_step(step, profile['hosts'])
        if rule.get('date_style', 'stamp') not in ('stamp', 'trailing_dmy'):
            raise ValueError('invalid_institution_archive_date_style')
        if 'publication_scope' in rule:
            _reviewed_url(rule['publication_scope'], profile['hosts'])
        for key in set(rule) - {'id', 'navigation', 'date_style', 'publication_scope'}:
            _selector(rule[key])


def _reviewed_url(url, hosts):
    if canonical_url(url) != url or urlsplit(url).hostname not in hosts:
        raise ValueError('invalid_institution_archive_url')


def _validate_step(step, hosts):
    if isinstance(step, str):
        _reviewed_url(step, hosts)
        return
    if not isinstance(step, dict) or not NAVIGATION <= set(step) <= NAVIGATION | NAVIGATION_OPTIONAL:
        raise ValueError('invalid_institution_archive_navigation_step')
    _selector(step['container'])
    _selector(step['link'])
    _reviewed_url(step['scope'], hosts)
    if any(not isinstance(step[key], str) or not 0 < len(step[key]) <= 100
           for key in ('container_id', 'caption') if key in step):
        raise ValueError('invalid_institution_archive_navigation_label')
    if 'latest_year' in step and step['latest_year'] is not True:
        raise ValueError('invalid_institution_archive_navigation_year')


def _matches(node, selector):
    tag, identifier, cls, attr, expected = selector
    values = node['attrs']
    if tag and tag != node['tag'] or identifier and identifier != values.get('id'):
        return False
    if cls and cls not in values.get('class', '').split():
        return False
    return attr is None or attr in values and (expected is None or expected in values[attr].split())


def _nodes(reader, selector, parent=None):
    return [node for node in reader.nodes if _matches(node, selector)
            and (parent is None or any(ancestor is parent for ancestor in node['parents']))]


def _url(node, parent):
    raw = node['attrs'].get('href')
    if not raw or raw.startswith('#') or 'href' in node['ambiguous_attrs']:
        raise ValueError('institution_archive_link_unavailable')
    return canonical_url(raw, parent)


def read_archive_html(response):
    """Decode and parse bounded HTML using its declared source character encoding."""
    content_type = response.headers.get('content-type', '')
    declared = re.search(r'charset\s*=\s*["\']?([\w-]+)', content_type, re.I)
    encoding = declared.group(1).lower() if declared else 'utf-8'
    if encoding not in ('utf-8', 'utf8', 'iso-8859-1', 'latin1', 'windows-1252'):
        raise SourceFailure('unsupported_institution_archive_charset')
    text = response.raw.decode(encoding).removeprefix('\ufeff')
    if not text.lstrip().startswith('<'):
        raise SourceFailure('unsupported_institution_archive_representation')
    return ArchiveHTML(text)


def _in_scope(url, scope):
    route, allowed = urlsplit(url), urlsplit(scope)
    return route.hostname == allowed.hostname and (route.path == allowed.path
                                                    or route.path.startswith(allowed.path.rstrip('/') + '/'))


def _nav_candidates(reader, step):
    if isinstance(step, str):
        return reader.links
    containers = _nodes(reader, _selector(step['container']))
    if 'container_id' in step:
        containers = [node for node in containers if node['attrs'].get('id') == step['container_id']]
    candidates = [node for container in containers for node in _nodes(reader, _selector(step['link']), container)]
    if 'caption' in step:
        candidates = [node for node in candidates if normalized(' '.join(node['text'])) == normalized(step['caption'])]
    return candidates


def _nav_target(response, step):
    urls = set()
    reader = read_archive_html(response)
    for node in _nav_candidates(reader, step):
        try:
            urls.add(_url(node, response.url))
        except ValueError:
            continue
    if isinstance(step, str):
        targets = urls & {step}
    else:
        targets = {url for url in urls if url != response.url and _in_scope(url, step['scope'])}
        if step.get('latest_year'):
            years = [(match.group(), url) for url in targets
                     if (match := re.fullmatch(r'(?:19|20)\d{2}', urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]))]
            latest = max((year for year, _ in years), default=None)
            targets = {url for year, url in years if year == latest}
    if not targets:
        raise SourceFailure('institution_archive_navigation_link_missing')
    if len(targets) != 1:
        raise SourceFailure('institution_archive_navigation_ambiguous')
    return targets.pop()


def _navigate(response, steps, fetch):
    seen = {response.url}
    for step in steps:
        target = _nav_target(response, step)
        if target in seen:
            raise SourceFailure('institution_archive_navigation_repeated')
        response = fetch(target, parent=response.url)
        if response.url in seen or isinstance(step, dict) and not _in_scope(response.url, step['scope']):
            raise SourceFailure('institution_archive_navigation_redirected')
        seen.update((target, response.url))
    return response


def _publication_stamp(nodes, style):
    found = set()
    for node in nodes:
        if {'datetime', 'itemprop'} & node['ambiguous_attrs']:
            raise ValueError('institution_archive_publication_date_ambiguous')
        raw = node['attrs'].get('datetime') or node['attrs'].get('content')
        if raw:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:[T ][\d:.+-]+Z?)?', raw):
                raise ValueError('institution_archive_publication_date_invalid')
            found.add(date.fromisoformat(raw[:10]))
        else:
            text = ''.join(node['text'])
            if style == 'trailing_dmy':
                match = re.search(r' - ([0-9]{2}/[0-9]{2}/[0-9]{4})\s*$', ' '.join(text.split()))
                text = match[1] if match else ''
            found.update(date.fromisoformat(value) for value in dates(text))
    if len(found) != 1:
        raise ValueError('institution_archive_publication_date_unqualified')
    return found.pop()


def _publication(stamps, anchors, url, profile, rule):
    style = rule.get('date_style', 'stamp')
    stamp = _publication_stamp(stamps, style)
    links = {(_url(node, url), ' '.join(''.join(node['text']).split())) for node in anchors}
    if len(links) != 1:
        raise ValueError('institution_archive_publication_link_unqualified')
    target, title = links.pop()
    scope = rule.get('publication_scope')
    if (not title or target == url or urlsplit(target).hostname not in profile['hosts']
            or scope and not _in_scope(target, scope)):
        raise ValueError('institution_archive_publication_link_unqualified')
    item = {'url': target, 'date': stamp.isoformat(), 'title': title[:500],
            'listing_url': url, 'kind': 'institution_listing', 'provider_id': None}
    if style == 'trailing_dmy':
        item.update(kind='institution_archive_lead', date_origin='linked_archive_caption')
    return stamp, item


def _by_row(reader, selector, rows):
    groups = {id(row): [] for row in rows}
    for node in _nodes(reader, selector):
        for owner in (node, *reversed(node['parents'])):
            if id(owner) in groups:
                groups[id(owner)].append(node)
                break
    return groups


def _archive_page(response, selectors, profile, rule):
    reader = read_archive_html(response)
    containers = _nodes(reader, selectors['container'])
    if len(containers) != 1:
        raise SourceFailure('institution_archive_container_unrecognized')
    container = containers[0]
    rows = _nodes(reader, selectors['rows'], container)
    if len(rows) > MAX_ROWS:
        raise SourceFailure('institution_archive_row_budget')
    empty = 'empty' in selectors and bool(_nodes(reader, selectors['empty'], container))
    if not rows and not empty or rows and empty:
        raise SourceFailure('institution_archive_inventory_unrecognized')
    stamps = _by_row(reader, selectors['date'], rows)
    anchors = _by_row(reader, selectors['links'], rows)
    publications, rejected = [], 0
    for row in rows:
        try:
            publications.append(_publication(stamps[id(row)], anchors[id(row)], response.url, profile, rule))
        except ValueError:
            rejected += 1
    return publications, rejected, reader, empty


def _archive_pagination(reader, url, selectors, empty):
    next_nodes = _nodes(reader, selectors['pagination']) if 'pagination' in selectors else []
    next_pages = {_url(node, url) for node in next_nodes}
    # An unconfigured next link is evidence that the current page is only a slice.
    known_next = _nodes(reader, _selector('a[rel=next]'))
    if any(_url(node, url) not in next_pages for node in known_next):
        raise SourceFailure('institution_archive_pagination_unrecognized')
    end = 'end' in selectors and bool(_nodes(reader, selectors['end']))
    if len(next_pages) > 1 or end and next_pages or empty and next_pages:
        raise SourceFailure('institution_archive_pagination_ambiguous')
    return next(iter(next_pages), None), end


def _next_response(next_url, current, fetch):
    old, new = urlsplit(current), urlsplit(next_url)
    if (old.hostname, old.path) != (new.hostname, new.path):
        raise SourceFailure('institution_archive_pagination_outside_route')
    response = fetch(next_url, parent=current)
    if response.url != next_url:
        raise SourceFailure('institution_archive_pagination_redirected')
    return response


def _observe_archive(origin, window, fetch, profile, rule, evidence, found):
    selectors = {key: _selector(rule[key]) for key in ('container', 'rows', 'date', 'links', 'pagination', 'end', 'empty')
                 if key in rule}
    selectors.setdefault('links', _selector('a[href]'))
    response = _navigate(origin, rule['navigation'], fetch)
    evidence['entry_url'] = response.url
    stamps, seen_urls, seen_bodies = set(), set(), set()
    title_conflicts = set()
    for _ in range(MAX_PAGES):
        key = digest(response.raw)
        if response.url in seen_urls or key in seen_bodies:
            raise SourceFailure('institution_archive_pagination_repeated')
        seen_urls.add(response.url)
        seen_bodies.add(key)
        evidence['pages'].append({'url': response.url, 'sha256': key})
        items, rejected, reader, empty = _archive_page(response, selectors, profile, rule)
        evidence['undated_or_invalid_rows'] += rejected
        for stamp, item in items:
            stamps.add(stamp)
            if window[0] <= stamp <= window[1]:
                identity = (item['url'], item['date'])
                if item['kind'] == 'institution_archive_lead':
                    # One gazette record can publish several distinct numbered acts together.
                    identity += (item['title'],)
                previous = found.setdefault(identity, item)
                if previous['title'] != item['title']:
                    title_conflicts.add(item['url'])
        next_url, end = _archive_pagination(reader, response.url, selectors, empty)
        if not next_url:
            break
        if next_url in seen_urls:
            raise SourceFailure('institution_archive_pagination_repeated')
        response = _next_response(next_url, response.url, fetch)
    else:
        raise SourceFailure('institution_archive_pagination_budget')
    evidence['date_bounds'] = [min(stamps).isoformat(), max(stamps).isoformat()] if stamps else None
    if title_conflicts:
        evidence['conflicting_listing_titles'] = sorted(title_conflicts)
        raise SourceFailure('institution_archive_listing_identity_conflict')
    if rule.get('date_style') == 'trailing_dmy':
        raise SourceFailure('institution_archive_caption_requires_publisher_confirmation')
    if evidence['undated_or_invalid_rows']:
        raise SourceFailure('institution_archive_rows_unqualified')
    # A recognized empty marker alone does not say which historical dates its archive covers.
    if not stamps or not (min(stamps) <= window[0] <= window[1] <= max(stamps)):
        raise SourceFailure('institution_archive_window_unbounded')
    if not end:
        raise SourceFailure('institution_archive_pagination_end_unverified')


def inspect_archive(root, window, fetch, profile):
    """Observe explicitly reviewed archive routes and preserve broader institution gaps."""
    validate_archives(profile)
    found, coverage = {}, []
    gaps = [{'reason': 'institution_archive_scope_pending', 'url': root}]
    origin = fetch(root)
    for rule in profile['archives']:
        evidence = {'id': rule['id'], 'state': 'complete', 'pages': [], 'undated_or_invalid_rows': 0}
        coverage.append(evidence)
        try:
            _observe_archive(origin, window, fetch, profile, rule, evidence, found)
        except ValueError as error:
            evidence['state'] = 'partial' if evidence['pages'] else 'blocked'
            evidence['reason'] = str(error)[:240]
            gaps.append({'reason': evidence['reason'], 'url': evidence.get('entry_url', origin.url), 'archive': rule['id']})
    return {'editions': [], 'publications': list(found.values()), 'gaps': gaps, 'archive_coverage': coverage}
