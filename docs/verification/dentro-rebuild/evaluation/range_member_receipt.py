"""Verify member archive attempts against retained official rosters and pages."""
import argparse
from collections import Counter
from datetime import date
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from range_receipt import (Bodies, REDIRECTS, canonical, decode, digest, hex_digest, public_url,
                           read_lines, request_evidence, require)

COLLECTION = re.compile(r'(?:todos os |portal de )?(?:concursos?(?: publicos?| e (?:selecoes|editais|estagios))?|'
                        r'processos? seletivos?(?: publicos?)?|recrutamento e selecao|oportunidades de trabalho|'
                        r'diario (?:oficial|eletronico|da justica|de contas)(?: (?:do|da|de) [\w ]+)?|'
                        r'boleti(?:m|ns) administrativos?)')


class MemberHTML(HTMLParser):
    """Retain element order, containment, and normalized text for evidence selectors."""

    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, raw, charset=None):
        super().__init__()
        self.nodes, self.stack, self.ignored = [], [], None
        require(0 < len(raw) <= 3 * 1024 * 1024, 'Invalid member HTML size')
        try:
            body = raw.decode(charset or 'utf-8-sig')
        except UnicodeDecodeError:
            if charset:
                raise
            body = raw.decode('iso-8859-1')
        require(body.lstrip().startswith('<'), 'Member response is not HTML')
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        if self.ignored:
            return
        if tag in ('script', 'style'):
            self.ignored = tag
            return
        values = dict(attrs)
        for key, value in attrs:
            if values.get(key) != value:
                values.pop(key, None)
        require(len(self.nodes) < 20000 and len(self.stack) < 80, 'Member HTML exceeds element limits')
        node = (tag, {key: value or '' for key, value in values.items()}, tuple(self.stack), [])
        self.nodes.append(node)
        if tag not in self.VOID:
            self.stack.append(len(self.nodes) - 1)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored:
                self.ignored = None
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.nodes[self.stack[index]][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.ignored:
            for index in self.stack:
                self.nodes[index][3].append(data)

    def select(self, selector, parent=None):
        parsed = re.fullmatch(r'([a-z]+[a-z0-9]*)?(?:#([\w-]+))?(?:\.([\w-]+))?(?:\[([\w-]+)\])?', selector)
        require(parsed and any(parsed.groups()), 'Unsupported member evidence selector')
        tag, identifier, cls, attr = parsed.groups()
        return [index for index, (name, attrs, parents, _) in enumerate(self.nodes)
                if (parent is None or parent in parents) and (not tag or name == tag)
                and (not identifier or attrs.get('id') == identifier)
                and (not cls or cls in attrs.get('class', '').split()) and (not attr or attr in attrs)]

    def text(self, index):
        return ' '.join(' '.join(self.nodes[index][3]).split())

    def attrs(self, index):
        return self.nodes[index][1]


def _url(href, base=None):
    raw = urlsplit(urljoin(base, href) if base else href)
    require(raw.scheme in ('http', 'https') and raw.hostname and raw.port in (None, 443)
            and not raw.username and not raw.password, 'Member URL has an unsupported origin')
    return public_url(raw._replace(scheme='https', netloc=raw.hostname, path=raw.path or '/', fragment='').geturl())


def _link(html, anchor, base):
    href = html.attrs(anchor)['href']
    if href and not href.startswith('#'):
        try:
            return _url(href, base)
        except ValueError:
            return None


def _roster(raw, url, rule):
    html = MemberHTML(raw, rule.get('charset', 'utf-8-sig'))
    containers = html.select(rule['container'])
    if 'heading_class' in rule:
        headings = html.select('h1.' + rule['heading_class'])
        require(len(headings) == 1 and html.text(headings[0]) == rule['heading'], 'Unexpected roster heading')
        containers = [index for index in containers if index > headings[0]][:1]
    require(len(containers) == 1, 'Unexpected roster container')
    if 'member_row' in rule:
        groups = [html.select(rule['members'], row) for row in html.select(rule['member_row'], containers[0])]
        require(all(len(group) == 1 for group in groups), 'Unexpected roster row links')
        anchors = [group[0] for group in groups]
    else:
        anchors = html.select(rule['members'], containers[0])
    names = {}
    for anchor in anchors:
        href, name = html.attrs(anchor).get('href'), html.text(anchor)
        require(href and len(href) <= 2048 and 0 < len(name) <= 500, 'Incomplete roster row')
        target = urljoin(url, href)
        parsed = urlsplit(target)
        require(not parsed.query and not parsed.fragment and re.fullmatch(rule['url_pattern'], target),
                'Unexpected roster member URL')
        _url(target)
        require(names.setdefault(target, name) == name, 'Ambiguous roster member name')
    require(0 < len(names) <= 2000, 'Unexpected roster size')
    return [{'url': target, 'name': name} for target, name in sorted(names.items())]


def _rows(checkpoints):
    for row in read_lines(checkpoints):
        require(hex_digest(row['receipt_digest']) == digest(canonical(row['result'])), 'Member receipt changed')
        yield row['receipt_digest'], row['result']


def _member_plan(checkpoints, roots, profiles):
    plan, windows, checked = {}, set(), set()
    profiles = {key: profile for key, profile in profiles.items() if 'member_discovery' in profile}
    bodies = Bodies(checkpoints.parent / 'bodies')
    for receipt, row in _rows(checkpoints):
        root = row['root']['id']
        if root not in profiles:
            continue
        require(root not in checked and roots.get(root) == row['root_url'], 'Unknown or duplicate official directory')
        checked.add(root)
        window = tuple(row['window'])
        start, end = map(date.fromisoformat, window)
        require(0 <= (end - start).days < 366 and row['day'] == start.isoformat(), 'Invalid roster date window')
        windows.add(window)
        rule, directory = profiles[root]['directory'], row['directory_coverage']
        url, key = directory['url'], directory['sha256']
        requests, _ = request_evidence(row['root_url'], row['requests'], bodies)
        expected = rule['navigation'][-1] if rule['navigation'] else row['root_url']
        require(url == expected and url in requests and requests[url][1] == key and directory['scope'] == rule['scope'],
                'Roster body is not the expected retained official response')
        members = _roster(bodies.read(key), url, rule)
        require(directory['members'] == members, 'Claimed roster differs from the retained membership block')
        for member in members:
            member_id = 'member-' + digest(canonical([root, member['url']]))
            plan[member_id] = {'directory_root': root, 'directory_url': url, 'directory_sha256': key,
                               'directory_receipt': receipt, 'member_url': member['url'], 'member_name': member['name']}
    require(plan and len(windows) == 1 and checked == profiles.keys(), 'Missing official roster or mixed date windows')
    return plan, windows.pop()


def _aliases(url):
    host = urlsplit(url).hostname
    return {host, host[4:] if host.startswith('www.') else 'www.' + host}


def _official(url, rule):
    host = urlsplit(url).hostname
    return host in rule.get('official_hosts', []) or any(host.endswith('.' + suffix) for suffix in rule['official_suffixes'])


def _scope(listed, home, rule):
    parts = urlsplit(listed)
    if urlsplit(home).hostname in rule.get('shared_hosts', []):
        segment = parts.path.strip('/').split('/', 1)[0]
        require(segment, 'Shared member portal has no owner path')
        parts = parts._replace(path='/' + segment)
    return parts._replace(netloc=urlsplit(home).netloc, path=parts.path.rstrip('/') or '/', query='').geturl()


def _owned(url, scope):
    parts, owner = urlsplit(url), urlsplit(scope)
    return parts.hostname == owner.hostname and (parts.path == owner.path
                                                 or parts.path.startswith(owner.path.rstrip('/') + '/'))


def _route(rows, start, target, parent, allowed):
    """Accept a recorded GET from a proven edge followed by in-scope redirects."""
    upstream = {(start, parent)}
    for request in rows:
        url, predecessor = request['url'], request['parent']
        if (url, predecessor) not in upstream and ((None, predecessor) not in upstream or not allowed(url)):
            continue
        if request['method'] != 'GET' or not allowed(url):
            continue
        if request['status'] == 200 and request.get('sha256') and url == target:
            return True
        if request['status'] in REDIRECTS:
            upstream.add((None, url))
    return False


def _homepage_link(raw, profile, rule):
    html = MemberHTML(raw)
    spec = rule['homepage']
    urls = set()
    for container in html.select(spec['container']):
        for anchor in html.select('a[href]', container):
            if 'icon' in spec and not html.select(spec['icon'], anchor):
                continue
            url = _link(html, anchor, profile)
            if not url:
                continue
            parts = urlsplit(url)
            if (_official(url, rule) and parts.hostname != urlsplit(profile).hostname and not parts.query
                    and (not spec.get('origin_only') or parts.path == '/')):
                urls.add(url)
    require(len(urls) == 1, 'Official member profile has no unique homepage')
    return urls.pop()


def _homepage(row, seed, home, rule, receipts, bodies):
    require(_official(seed, rule), 'Member homepage has an unqualified official origin')
    rows = row['requests']
    listed, parent = seed, None
    if 'homepage' in rule:
        for candidate in receipts:
            if _route(rows, seed, candidate, None, lambda url: urlsplit(url).hostname in _aliases(seed)):
                try:
                    listed = _homepage_link(bodies.read(receipts[candidate][1]), candidate, rule)
                except ValueError:
                    continue
                if _route(rows, listed, home, candidate, lambda url: urlsplit(url).hostname in _aliases(listed)):
                    parent = candidate
                    break
        require(parent is not None, 'Member homepage lacks a link from the official profile')
    else:
        require(_route(rows, seed, home, None, lambda url: urlsplit(url).hostname in _aliases(seed)),
                'Member homepage lacks a route from the official roster link')
    scope = _scope(listed, home, rule)
    require(_owned(home, scope), 'Member homepage redirected outside its owner scope')
    return scope


def _component(html, anchor, base):
    parents = html.nodes[anchor][2]
    for index in parents:
        tag, attrs, _, _ = html.nodes[index]
        tokens = attrs.get('class', '').split() + [attrs.get('id', '')]
        if tag in ('nav', 'header', 'footer') or any(
                re.search(r'(?:^|-)(?:nav|menu|navbar|navigation|footer|header)(?:-|$)', value) for value in tokens):
            return None
    paragraph = lambda index: html.nodes[index][0] == 'div' and 'paragraph' in html.attrs(index).get('class', '').split()
    component = next((index for index in reversed(parents)
                      if paragraph(index) or html.attrs(index).get('itemtype', '').endswith('/CreativeWork')), None)
    if component is None:
        return None
    named = [index for index in html.select('[itemprop]', component) if html.attrs(index)['itemprop'] == 'name']
    links = [index for index in html.select('a[href]', component)
             if any(index in html.nodes[name][2] for name in named) and _link(html, index, base) not in (None, base)]
    if links and anchor != links[0]:
        return None
    times = html.select('time', component)
    published = [index for index in times if html.attrs(index).get('itemprop') == 'datePublished']
    if not published and paragraph(component) and len(times) == 1 and not html.attrs(times[0]).get('itemprop'):
        published = times
    try:
        stamps = {date.fromisoformat(html.attrs(index).get('datetime', '')[:10]).isoformat() for index in published}
    except ValueError:
        return None
    if len(stamps) == 1:
        return stamps.pop(), html.text(named[0] if named else anchor)[:500]
    return None


def _verify_member(row, enrolled, window, rule, bodies):
    source = row.get('member_source')
    require(source == enrolled and tuple(row['window']) == window and row['day'] == window[0],
            'Member attempt disagrees with its roster or date')
    seed = _url(source['member_url'])
    require(seed == row['root_url'], 'Member root differs from its directory link')
    receipts, _ = request_evidence(seed, row['requests'], bodies)
    coverage = row.get('archive_coverage', [])
    require(len(coverage) <= 1 and row['state'] in ('partial', 'blocked') and row['gaps'] and not row['editions'],
            'Unknown archive was reported complete')
    if not coverage or not coverage[0]['pages']:
        require(row['state'] == 'blocked' and not row['publications'], 'Member absence has no retained proof')
        return 'blocked'
    archive = coverage[0]
    home = public_url(archive['pages'][0]['url'])
    require(home in receipts, 'Member homepage has no authoritative request')
    scope = _homepage(row, seed, home, rule, receipts, bodies)
    require(archive['scope'] == scope and archive['kind'] == 'member_archive_discovery',
            'Claimed member archive owner differs from the official homepage')
    pages = {}
    for page in archive['pages']:
        url, key = public_url(page['url']), hex_digest(page['sha256'])
        require(url in receipts and receipts[url][1] == key and _owned(url, scope),
                'Member archive page has no in-scope authoritative response')
        require(url == home or any(_route(row['requests'], start, url, parent, lambda edge: _owned(edge, scope))
                                  for parent, html in pages.items() for anchor in html.select('a[href]')
                                  if (start := _link(html, anchor, parent)) and _owned(start, scope)),
                'Member archive page is not reachable from an in-scope retained link')
        pages[url] = MemberHTML(bodies.read(key))
    collections = {url for url, html in pages.items() if _collection_heading(html)}
    require(row['state'] == 'partial' and collections == set(archive['archive_urls']),
            'Member archive claims differ from verified collection headings')
    for lead in row['publications']:
        _lead(lead, pages, scope, window)
    return 'archive_found' if archive['archive_urls'] else 'homepage_only'


def _collection_heading(html):
    for index, (tag, _, parents, _) in enumerate(html.nodes):
        if tag not in ('h1', 'h2') or any(html.nodes[parent][0] in ('nav', 'header', 'footer', 'aside') for parent in parents):
            continue
        plain = unicodedata.normalize('NFD', html.text(index).casefold())
        label = ''.join(letter for letter in plain if unicodedata.category(letter) != 'Mn').partition(' | ')[0]
        if COLLECTION.fullmatch(label):
            return True
    return False


def _lead(lead, pages, scope, window):
    listing, target = lead['listing_url'], public_url(lead['url'])
    require(lead['kind'] == 'institution_archive_lead' and lead['date_origin'] == 'component_publication_time'
            and window[0] <= lead['date'] <= window[1] and listing in pages and _owned(target, scope) and target != listing,
            'Member lead lost its exact publication date or listing')
    html = pages[listing]
    require(any(_component(html, anchor, listing) == (lead['date'], lead['title'])
                for anchor in html.select('a[href]') if target == _link(html, anchor, listing)),
            'Member lead has no matching title and publication date in its listing component')


def assess_members(rosters, checkpoints, roots, profiles):
    """Account for blocked, homepage-only and archive-linked outcomes across the entire roster."""
    plan, window = _member_plan(rosters, roots, profiles)
    checked, summary, details, verified = set(), {}, [], 0
    for path in checkpoints:
        bodies = Bodies(path.parent / 'bodies')
        for _, row in _rows(path):
            key = row['root']['id']
            require(key in plan and key not in checked, 'Unknown or duplicate member observation')
            root = plan[key]['directory_root']
            state = _verify_member(row, plan[key], window, profiles[root]['member_discovery'], bodies)
            checked.add(key)
            stats = summary.setdefault(root, Counter())
            stats[state] += 1
            stats['dated_leads'] += len(row['publications'])
            details.append({'id': key, 'directory_root': root, 'member': plan[key]['member_name'],
                            'url': row['root_url'], 'state': state, 'gaps': row['gaps']})
        verified += len(bodies.sizes)
    require(checked == plan.keys(), 'One or more official roster entries were skipped')
    return {'window': window, 'members': len(checked), 'groups': summary,
            'retained_bodies_verified': verified, 'details': details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rosters', required=True, type=Path)
    parser.add_argument('--profiles', required=True, type=Path)
    parser.add_argument('--roots', required=True, type=Path)
    parser.add_argument('checkpoints', nargs='+', type=Path)
    args = parser.parse_args()
    try:
        config = decode(args.profiles.read_bytes())
        require(config['version'] == 1, 'Unknown member source profiles version')
        roots = {row['id']: public_url(row['url']) for row in decode(args.roots.read_bytes())['roots']}
        result = assess_members(args.rosters, args.checkpoints, roots, config['profiles'])
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f'Member receipt rejected: {error}\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
