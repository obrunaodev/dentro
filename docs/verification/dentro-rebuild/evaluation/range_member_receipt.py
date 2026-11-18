"""Verify member archive attempts against retained official rosters and pages."""
import argparse
from collections import Counter
from datetime import date, datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlencode, urljoin, urlsplit

from range_receipt import (Bodies, REDIRECTS, TRF4_MONTH_FORM, canonical, decode, digest, hex_digest, public_url,
                           read_lines, request_evidence, require)
from range_member_gazette_receipt import DPMG, TCESP, verify_member_gazette
from range_pbh_recruitment_receipt import verify_pbh_member

COLLECTION = re.compile(r'(?:\d{1,2}(?:\.\d{1,2})*(?:[.)-]?\s+|-\s*))?(?:todos os |portal de )?'
                        r'(?:concursos?(?: publicos?)?(?: e (?:selecoes|editais|estagios|processos seletivos))?|'
                        r'processos? seletivos?(?: publicos?| e resultados)?|recrutamento e selecao|oportunidades de trabalho|'
                        r'diarios? (?:oficia(?:l|is)|eletronicos?|da justica|de contas)(?: (?:do|da|de) [\w ]+)?|'
                        r'boleti(?:m|ns) administrativos?)')


class MemberHTML(HTMLParser):
    """Retain element order, containment, and normalized text for evidence selectors."""

    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, raw, charset=None):
        super().__init__()
        self.nodes, self.stack, self.ignored = [], [], None
        self.ambiguous = {}
        require(0 < len(raw) <= 3 * 1024 * 1024, 'Invalid member HTML size')
        try:
            body = raw.decode(charset or 'utf-8-sig')
        except UnicodeDecodeError:
            if charset:
                raise
            body = raw.removeprefix(b'\xef\xbb\xbf').decode('iso-8859-1')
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
                self.ambiguous.setdefault(len(self.nodes), set()).add(key)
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
        parsed = re.fullmatch(r'([a-z]+[a-z0-9]*)?(?:#([\w-]+))?(?:\.([\w-]+))?(?:\[([\w-]+)(?:=([\w-]+))?\])?', selector)
        require(parsed and any(parsed.groups()), 'Unsupported member evidence selector')
        tag, identifier, cls, attr, expected = parsed.groups()
        return [index for index, (name, attrs, parents, _) in enumerate(self.nodes)
                if (parent is None or parent in parents) and (not tag or name == tag)
                and (not identifier or attrs.get('id') == identifier) and (not cls or cls in attrs.get('class', '').split())
                and (not attr or attr in attrs and (expected is None or expected in attrs[attr].split()))]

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
    return (bool(_aliases(url) & set(rule.get('official_hosts', ()))) or host in rule.get('shared_hosts', ())
            or any(host.endswith('.' + suffix) for suffix in rule['official_suffixes']))


def _home_hosts(url, rule):
    result, parts = _aliases(url), urlsplit(url)
    if parts.path == '/' and not parts.query:
        alias = rule.get('home_redirect_hosts', {}).get(parts.hostname)
        if alias:
            target = _url('https://' + alias + '/')
            if _official(target, rule):
                result.update(_aliases(target))
    return result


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
            profile_parts = urlsplit(profile)
            first = parts.path.strip('/').split('/', 1)[0]
            profile_first = profile_parts.path.strip('/').split('/', 1)[0]
            same_owner = parts.hostname == profile_parts.hostname and (
                parts.hostname not in rule.get('shared_hosts', ()) or not first or first == profile_first)
            if (_official(url, rule) and not same_owner and (not parts.query or url in spec.get('query_urls', ()))
                    and (not spec.get('origin_only') or parts.path == '/')):
                urls.add(url)
    require(len(urls) == 1, 'Official member profile has no unique homepage')
    return urls.pop()


def _homepage_route(rows, start, target, parent, rule):
    if _route(rows, start, target, parent, lambda url: urlsplit(url).hostname in _home_hosts(start, rule)):
        return start
    parts = urlsplit(start)
    if parts.path == '/':
        for shared in rule.get('shared_hosts', ()):
            suffix = '.' + shared.removeprefix('www.')
            member = parts.hostname.removeprefix('www.').removesuffix(suffix)
            if not parts.hostname.endswith(suffix) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', member):
                continue
            target_scope = 'https://' + shared + '/' + member
            if _route(rows, start, target, parent,
                      lambda url: urlsplit(url).hostname in _aliases(start) or _owned(url, target_scope)):
                return target_scope
    return None


def _homepage(row, seed, home, rule, receipts, bodies):
    require(_official(seed, rule), 'Member homepage has an unqualified official origin')
    rows = row['requests']
    listed, parent = seed, None
    if 'homepage' in rule:
        for candidate in receipts:
            if _route(rows, seed, candidate, None, lambda url: urlsplit(url).hostname in _home_hosts(seed, rule)):
                try:
                    listed = _homepage_link(bodies.read(receipts[candidate][1]), candidate, rule)
                except ValueError:
                    continue
                selected = _homepage_route(rows, listed, home, candidate, rule)
                if selected:
                    listed = selected
                    parent = candidate
                    break
        require(parent is not None, 'Member homepage lacks a link from the official profile')
    else:
        require(_route(rows, seed, home, None, lambda url: urlsplit(url).hostname in _home_hosts(seed, rule)),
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


def _member_index_date(html, index, style):
    if style == 'machine':
        attrs = html.attrs(index)
        raw = attrs.get('datetime') or attrs.get('content')
        require(not {'datetime', 'content', 'itemprop'} & html.ambiguous.get(index, set())
                and attrs.get('itemprop') == 'datePublished' and raw and re.fullmatch(
            r'\d{4}-\d{2}-\d{2}(?:[T ][\d:.+-]+Z?)?', raw), 'Unqualified index publication date')
        return date.fromisoformat(raw[:10]).isoformat()
    parts = re.findall(r'\b(\d{2})/(\d{2})/(\d{4})\b', html.text(index))
    require(style == 'display' and len(parts) == 1, 'Unqualified index publication date')
    day, month, year = map(int, parts[0])
    return date(year, month, day).isoformat()


def _member_index_row(html, url, selections, rule):
    require(all(len(matches) == 1 for matches in selections), 'Ambiguous member publication row')
    stamp, link, title = (matches[0] for matches in selections)
    target = _link(html, link, url)
    caption = html.text(title)[:500]
    require(target and target != url and _owned(target, rule['publication_scope']) and caption,
            'Unqualified reviewed publication link')
    return {'url': target, 'listing_url': url, 'date': _member_index_date(html, stamp, rule['date_style']),
            'title': caption, 'kind': 'institution_archive_lead', 'date_origin': 'reviewed_member_index'}


def _reviewed_index(html, url, rule, window):
    containers = html.select(rule['container'])
    if 'container_marker' in rule:
        containers = [item for item in containers if html.select(rule['container_marker'], item)]
    if len(containers) != 1:
        return None, []
    rows = {row: [[], [], []] for row in html.select(rule['rows'], containers[0])}
    if not 1 <= len(rows) <= 2000:
        return None, []
    for column, key in enumerate(('date', 'link', 'title')):
        for index in html.select(rule[key]):
            owner = next((p for p in reversed((*html.nodes[index][2], index)) if p in rows), None)
            if owner is not None:
                rows[owner][column].append(index)
    publications = []
    for selections in rows.values():
        try:
            publications.append(_member_index_row(html, url, selections, rule))
        except ValueError:
            continue
    stamps = [item['date'] for item in publications]
    qualified = (0 < len(stamps) == len(rows) <= 2000 and stamps == sorted(stamps, reverse=True)
                 and len({r['url'] for r in publications}) == len(rows)
                 and stamps[-1] < window[0] <= window[1] < stamps[0])
    proof = {'url': url, 'date_bounds': [stamps[-1], stamps[0]], 'state': 'qualified', 'rows': len(rows)} if qualified else None
    return proof, [item for item in publications if window[0] <= item['date'] <= window[1]]


def _filter_count(html, rule, fields):
    view, = html.select(rule['view'])
    require(rule['view_class'] in html.attrs(view).get('class', '').split(), 'Unexpected date-filter view')
    form, = html.select('form.views-exposed-form', view)
    attrs = html.attrs(form)
    dates = [html.attrs(index) for index in html.select('input[type=date]', form)]
    require(attrs.get('action') == urlsplit(rule['url']).path and attrs.get('method') == 'get'
            and len(dates) == len(fields) and {item.get('name'): item.get('value') for item in dates} == fields,
            'Member date-filter form does not acknowledge the window')
    for index in html.select('select', form):
        selected, = html.select('option[selected]', index)
        require(html.attrs(selected).get('value') == 'All', 'Member date-filter has a second restriction')
    require(not any(html.attrs(index).get('value') for index in html.select('input', form)
                    if html.attrs(index).get('type') in ('text', 'search', 'number')),
            'Member date-filter has a second restriction')
    require(not (html.select('a[rel=next]', view) or html.select('ul.pager', view)), 'Unexpected date-filter pagination')
    rows, empty, footer = (html.select('div.view-' + label, view) for label in ('content', 'empty', 'footer'))
    if len(empty) == 1 and not rows and not footer and html.text(empty[0]) == 'Não há resultado para a pesquisa.':
        return 0
    require(not empty and len(rows) == len(footer) == 1, 'Unexpected date-filter results')
    links = {_link(html, index, rule['url']) for index in html.select('a[href]', rows[0])}
    count = re.fullmatch(r'Nº de Publicações: (\d+)', html.text(footer[0]))
    require(count and int(count[1]) == len(links) and links and all(
        url and _owned(url, rule['publication_scope']) for url in links), 'Invalid member date-filter results')
    return len(links)


def _verify_filtered_index(claim, home, window, rule, pages, receipts, bodies):
    url = rule['url']
    fields = dict(zip(rule['fields'], window, strict=True))
    query = url + '?' + urlencode(fields)
    require(url in receipts and query in receipts and receipts[url][0] == home and receipts[query][0] == url
            and any(_link(pages[home], index, home) == url for index in pages[home].select('a[href]')),
            'Member date-filter view lacks its exact source route')
    baseline, result = receipts[url][1], receipts[query][1]
    rows = _filter_count(MemberHTML(bodies.read(baseline)), rule, dict.fromkeys(fields, ''))
    count = _filter_count(MemberHTML(bodies.read(result)), rule, fields)
    require(rows and claim == {'kind': 'member_publication_date_filter', 'state': 'qualified', 'url': url,
                               'source_url': home, 'sha256': baseline, 'rows': rows,
                               'query_url': query, 'query_sha256': result, 'query_rows': count},
            'Member date-filter claim differs from retained rows')


def _indexed_publications(pages, rules, window):
    indexes, leads = [], {}
    for url, html in pages.items():
        if url in rules:
            proof, publications = _reviewed_index(html, url, rules[url], window)
            if proof:
                indexes.append(proof)
            leads.update({(item['url'], item['date']): item for item in publications})
    return indexes, sorted(leads.values(), key=lambda x: (x['url'], x['date']))


def _trf4_index_rows(index, bodies, window):
    raw = bodies.read(index['sha256'])
    html = MemberHTML(raw, 'iso-8859-1')
    heading = html.select('strong.titulo', html.select('div#divConteudo')[0])
    require(len(heading) == 1 and html.text(heading[0]) == 'Diário Eletrônico - Edições Anteriores',
            'TRF4 response is not a monthly edition index')
    month_names = 'janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split()
    year, month = map(int, index['month'].split('-'))
    controls = [key for key in html.select('b') if html.text(key).casefold() ==
                f'{month_names[month - 1]} {year}']
    labels = [key for key in html.select('b') if html.text(key) == 'Publicações Administrativas']
    require(len(controls) == len(labels) == 1 and controls[0] < labels[0], 'TRF4 monthly heading has no exact section')
    parent = html.nodes[labels[0]][2][-1]
    boundary = next((key for key in html.select('div[align]', parent) if key > labels[0]), len(html.nodes))
    matches = {}
    for anchor in html.select('a[href]', parent):
        if labels[0] < anchor < boundary:
            label = re.fullmatch(r'(\d\d/\d\d/20\d\d)\s+-\s+Diário Eletrônico(?: Extraordinário)?\s+Nº\s+\d+',
                                 html.text(anchor))
            require(label, 'Unverified TRF4 edition caption')
            day = datetime.strptime(label[1], '%d/%m/%Y').date().isoformat()
            require(day.startswith(index['month']), 'TRF4 edition belongs to another month')
            if window[0] <= day <= window[1]:
                matches.setdefault(day, []).append(_link(html, anchor, TRF4_MONTH_FORM))
    stated = {entry['date']: entry['edition_urls'] for entry in index['days']}
    require(len(stated) == len(index['days']) and all(window[0] <= day <= window[1] for day in stated)
            and {key: urls for key, urls in stated.items() if urls} == matches, 'TRF4 index omits or adds edition URLs')
    return {url: day for day, values in matches.items() for url in values}


def _verify_trf4(row, coverages, receipts, bodies, window):
    editions = {}
    for index in coverages:
        url, key = index['url'], index['sha256']
        sources = [claim for claim in row['requests'] if claim['url'] == url and claim.get('sha256') == key]
        require(index['kind'] == 'trf4_administrative_editions' and url == TRF4_MONTH_FORM
                and index['date_basis'] == 'disclosure_date' and len(sources) == 1
                and sources[0]['method'] == 'POST' and sources[0]['status'] == 200, 'TRF4 index has no official form response')
        editions.update(_trf4_index_rows(index, bodies, window))
    attachments = {attachment['url']: attachment for attachment in row['attachments']}
    identifiers = {}
    for edition in row['editions']:
        pdf = edition['pdf_url']
        require(pdf in editions and edition['date'] == editions[pdf] and pdf in receipts
                and receipts[pdf] == (TRF4_MONTH_FORM, edition['pdf_sha256'])
                and edition['id'] == digest(pdf.encode()), 'TRF4 PDF has no exact dated administrative edition')
        identifiers[edition['id']] = edition
    for lead in row['publications']:
        if lead['kind'] == 'page_lead':
            edition = identifiers.get(lead['edition_id'])
            evidence = attachments.get(lead['url'])
            require(edition and evidence and lead['date'] == edition['date'] and evidence['url'] == edition['pdf_url']
                    and lead['pdf_sha256'] == evidence['pdf_sha256'] == edition['pdf_sha256']
                    and lead['page_text_sha256'] == evidence['page_text_sha256'], 'TRF4 page lead has no retained native evidence')
            pages = bodies.read(evidence['page_text_sha256']).decode().split('\f')
            require(len(pages) == evidence['pages'] and 1 <= lead['page'] <= len(pages)
                    and pages[lead['page'] - 1].strip(), 'TRF4 page lead has no corresponding native page')


def _verify_trf6(row, home, index, receipts, bodies, window):
    charter = home + 'carta-de-servicos-trf6/'
    hub = home + 'institucional/publicacoes/'
    listing = hub + 'editais/'
    kind = 'trf6_administrative_notice_index'
    require(index['url'] == listing and index['kind'] == kind and listing in receipts
            and receipts[listing] == (hub, index['sha256']) and hub in receipts and receipts[hub][0] == charter
            and charter in receipts and receipts[charter][0] == home and not row['editions'],
            'TRF6 notice index has no official publication navigation')
    for predecessor, child in ((home, charter), (charter, hub), (hub, listing)):
        html = MemberHTML(bodies.read(receipts[predecessor][1]))
        require(any(_link(html, anchor, predecessor) == child for anchor in html.select('a[href]')),
                'TRF6 notice page is missing an official link')
    html = MemberHTML(bodies.read(index['sha256']))
    tables = [html.select('tr', figure) for figure in html.select('figure.wp-block-table')]
    matches = [rows for rows in tables if rows and [html.text(cell) for cell in html.select('td', rows[0])]
               == ['Data da Publicação', 'Ato']]
    require(len(matches) == 1, 'TRF6 notice table is absent or ambiguous')
    dates, leads, invalid = [], {}, 0
    for item in matches[0][1:]:
        try:
            stamp, text = html.select('td', item)
            day = datetime.strptime(html.text(stamp), '%d/%m/%Y').date().isoformat()
            anchors = html.select('a[href]', text)
            url, = {_link(html, anchor, listing) for anchor in anchors}
            require(url and re.fullmatch(r'https://(?:portal|sistemas|www)[.]trf1[.]jus[.]br/dspace/handle/123/[1-9][0-9]{0,10}', url),
                    'Unverified TRF6 notice document')
            title = ' '.join(html.text(anchor) for anchor in anchors)[:500]
            require(title, 'TRF6 notice is missing its title')
        except ValueError:
            invalid += 1
            continue
        dates.append(day)
        if window[0] <= day <= window[1]:
            leads[url, day] = {'kind': 'institution_archive_lead', 'url': url, 'listing_url': listing, 'date': day,
                               'title': title, 'date_origin': kind}
    require(dates and index['date_bounds'] == [min(dates), max(dates)] and index['rows'] == len(dates)
            and index['unqualified_rows'] == invalid, 'TRF6 dated inventory differs from the official body')
    require([lead for lead in row['publications'] if lead.get('date_origin') == kind] == list(leads.values()),
            'TRF6 notice leads differ from the exact official rows')


def _verify_member(row, enrolled, window, rule, bodies):
    source = row.get('member_source')
    require(source == enrolled and tuple(row['window']) == window and row['day'] == window[0],
            'Member attempt disagrees with its roster or date')
    seed = _url(source['member_url'])
    require(seed == row['root_url'], 'Member root differs from its directory link')
    receipts, _ = request_evidence(seed, row['requests'], bodies)
    coverage = row.get('archive_coverage', [])
    require(row['state'] in ('partial', 'blocked') and row['gaps'], 'Unknown archive was reported complete')
    if not coverage or not coverage[0]['pages']:
        require(row['state'] == 'blocked' and not (row['publications'] or row['editions']),
                'Member absence has no retained proof')
        return 'blocked'
    archive = coverage[0]
    home = public_url(archive['pages'][0]['url'])
    require(home in receipts, 'Member homepage has no authoritative request')
    scope = _homepage(row, seed, home, rule, receipts, bodies)
    require(archive['scope'] == scope and archive['kind'] == 'member_archive_discovery',
            'Claimed member archive owner differs from the official homepage')
    if len(coverage) > 1:
        if rule.get('trf4_administrative_editions') and home == 'https://www.trf4.jus.br/trf4/controlador.php?acao=principal':
            _verify_trf4(row, coverage[1:], receipts, bodies, window)
        elif rule.get('trf6_administrative_notices') and home == 'https://portal.trf6.jus.br/' and len(coverage) == 2:
            _verify_trf6(row, home, coverage[1], receipts, bodies, window)
        elif home in (DPMG, TCESP) and len(coverage) == 2:
            verify_member_gazette(row, home, window, coverage[1], receipts, bodies, MemberHTML)
        elif (source['directory_root'] == 'bh-executive' and len(coverage) == 2
              and coverage[1]['kind'] == 'pbh_member_recruitment_index'):
            verify_pbh_member(row, home, scope, coverage[1], receipts, bodies)
        else:
            raise ValueError('Unexpected member archive protocol')
    else:
        require(not row['editions'], 'Member editions have no independently qualified archive')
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
    rules = rule.get('publication_indexes', {})
    indexes, indexed_leads = _indexed_publications(pages, rules, window)
    require([entry for entry in archive.get('publication_indexes', ()) if entry['state'] == 'qualified'] == indexes,
            'Member archive date window differs from its reviewed index')
    collections = {url for url, html in pages.items() if _collection_heading(html)} | (pages.keys() & rules.keys())
    require(row['state'] == 'partial' and collections == set(archive['archive_urls']),
            'Member archive claims differ from verified collection headings')
    member_leads = [lead for lead in row['publications'] if lead.get('date_origin') == 'reviewed_member_index']
    require(sorted(member_leads, key=lambda x: (x['url'], x['date'])) == indexed_leads,
            'Member leads differ from the reviewed publication rows')
    for lead in row['publications']:
        if lead['kind'] != 'page_lead' or len(coverage) == 1:
            if lead.get('date_origin') == 'reviewed_member_index' or (
                    len(coverage) == 2 and coverage[1]['kind'] == lead.get('date_origin') == 'trf6_administrative_notice_index'):
                continue
            if (len(coverage) == 2 and coverage[1]['kind'] == 'pbh_member_recruitment_index'
                    and lead.get('date_origin') == 'pbh_member_edital_publication_date'):
                continue
            _lead(lead, pages, scope, window)
    filtered = archive.get('filtered_publication_index')
    if filtered:
        filter_rule = rule.get('date_filter_indexes', {}).get(scope)
        require(filter_rule, 'Member date-filter enrollment unverified')
        _verify_filtered_index(filtered, home, window, filter_rule, pages, receipts, bodies)
    if indexes or filtered or len(coverage) > 1 and all(
            item.get('status') != 'partial' for item in coverage[1:]):
        return 'dated_index_qualified'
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
