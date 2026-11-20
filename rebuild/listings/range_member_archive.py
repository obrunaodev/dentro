"""Discover member-owned archives without inferring completeness from a homepage."""
from datetime import date
from heapq import heappop, heappush
import re
import time
from urllib.parse import unquote, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _in_scope, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_member_gazettes import TCESP_KIND, TCESP_LANDING, read_member_html, scan_member_gazette
from rebuild.listings.range_member_publications import filtered_member_index, publication_index

ARCHIVE = re.compile(r'\b(?:concursos? publicos?|concursos?|processos? seletivos?(?: publicos?)?|'
                     r'recrutamento e selecao|oportunidades de trabalho|'
                     r'diarios? (?:oficia(?:l|is)|eletronicos?|da justica|de contas)|boleti(?:m|ns) administrativos?)\b')
EXCLUDE = re.compile(r'\b(?:licitacoes?|residencia|selecoes? internas?|concursos? de remo[cç][aã]o|premios?|'
                     r'literatur[ae]|literarios?|videos?|presepios?|arte contemporanea|'
                     r'fornecedores|contratos? de gestao|informacoes classificadas)\b')
COLLECTION = re.compile(r'^(?:todos os |portal (?:de )?)?(?:concursos?(?: publicos?)?(?: e (?:selecoes|editais|estagios|'
                        r'processos seletivos))?|processos? seletivos?(?: publicos?| e resultados)?|'
                        r'recrutamento e selecao|oportunidades de trabalho|'
                        r'diarios? (?:oficia(?:l|is)|eletronicos?|da justica|de contas)(?: (?:do|da|de) [\w ]+)?|'
                        r'boleti(?:m|ns) administrativos?)$')
DIRECTORY = {'acesso a informacao', 'transparencia', 'institucional', 'servidores', 'gestao de pessoas',
             'trabalhe conosco', 'editais e selecoes', 'servidores ou empregados publicos',
             'servidores (ou empregados publicos)'}
MENU_NUMBER = re.compile(r'^\d{1,2}(?:\.\d{1,2})*(?:[.)-]?\s+|-\s*)')
DOWNLOAD_PATH = re.compile(r'\.(?:pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|gif)(?:/|$)', re.I)
PAGE_LOOKUP = re.compile(r'page_id=[1-9][0-9]{0,11}')
# Some publishers leave off the file extension on their download routes.
DOWNLOAD_SIGNATURES = (b'%PDF-', b'PK\x03\x04', bytes.fromhex('d0cf11e0a1b11ae1'), b'\x89PNG\r\n\x1a\n')
MAX_PAGES = 8
MAX_SECONDS = 14
# PBH can take seven seconds each to answer a member's two search forms.
PBH_MEMBER_SECONDS = 24


def permitted_host(url, rule):
    """Require a public-sector namespace or an explicitly reviewed official organization domain."""
    host = urlsplit(canonical_url(url)).hostname
    return (bool(host_aliases(url) & set(rule.get('official_hosts', ()))) or host in rule.get('shared_hosts', ())
            or any(host.endswith('.' + suffix) for suffix in rule['official_suffixes']))


def host_aliases(url):
    """Scope exact and www aliases to the institution's selected origin."""
    host = urlsplit(url).hostname
    return {host, host[4:] if host.startswith('www.') else 'www.' + host}


def _home_hosts(url, rule):
    hosts = host_aliases(url)
    parts = urlsplit(url)
    if parts.path == '/' and not parts.query:
        reviewed = rule.get('home_redirect_hosts', {}).get(parts.hostname)
        if reviewed and permitted_host('https://' + reviewed + '/', rule):
            hosts.update(host_aliases('https://' + reviewed + '/'))
    return hosts


def _owner_scope(url, rule):
    parts = urlsplit(url)
    if parts.hostname not in rule.get('shared_hosts', ()):
        return parts._replace(path=parts.path.rstrip('/') or '/', query='').geturl()
    segment = parts.path.strip('/').split('/', 1)[0]
    if not segment:
        raise SourceFailure('member_shared_origin_without_path')
    return parts._replace(path='/' + segment, query='').geturl()


def _listed_homepage(response, rule):
    reader = read_archive_html(response)
    spec = rule['homepage']
    card = urlsplit(response.url)
    containers = _nodes(reader, _selector(spec['container']))
    urls = set()
    card_segment = card.path.strip('/').split('/', 1)[0]
    for container in containers:
        for anchor in _nodes(reader, _selector('a[href]'), container):
            if 'icon' in spec and not _nodes(reader, _selector(spec['icon']), anchor):
                continue
            try:
                url = _url(anchor, response.url)
            except ValueError:
                continue
            parts = urlsplit(url)
            same = parts.hostname == card.hostname
            # A directory and a member can share a portal origin. A directory-card path never enrolls the site.
            member_segment = parts.path.strip('/').split('/', 1)[0]
            if (same and (parts.hostname not in rule.get('shared_hosts', ()) or not member_segment or member_segment == card_segment)
                    or parts.query and url not in spec.get('query_urls', ()) or not permitted_host(url, rule)
                    or spec.get('origin_only') and parts.path != '/'):
                continue
            urls.add(url)
    if len(urls) != 1:
        raise SourceFailure('member_profile_homepage_missing_or_ambiguous')
    return urls.pop()


def _shared_redirects(home, rule):
    parts = urlsplit(home)
    source = parts.hostname.removeprefix('www.')
    redirects = {}
    if parts.path != '/':
        return redirects
    for target in rule.get('shared_hosts', ()):
        suffix = '.' + target.removeprefix('www.')
        short = source.removesuffix(suffix)
        if source.endswith(suffix) and re.fullmatch(r'[a-z0-9][a-z0-9-]*', short):
            redirects[target] = f'https://{target}/{short}'
    return redirects


def _member_homepage(seed, fetch, rule):
    if not permitted_host(seed, rule):
        raise SourceFailure('member_portal_host_unqualified')
    fetch.hosts = fetch.hosts | _home_hosts(seed, rule)
    profile = fetch(seed)
    if 'homepage' not in rule:
        return profile, seed
    # Only the official directory's dedicated site field can authorize a new origin.
    home = _listed_homepage(profile, rule)
    redirects = _shared_redirects(home, rule)
    aliases = _home_hosts(home, rule)
    fetch.hosts = fetch.hosts | aliases | redirects.keys()
    response = fetch(home, parent=profile.url)
    host = urlsplit(response.url).hostname
    if host in redirects and _in_scope(response.url, redirects[host]):
        return response, redirects[host]
    if host not in aliases:
        raise SourceFailure('member_homepage_redirect_unverified')
    return response, home


def _owned_url(raw, base, scope):
    if not raw or raw.startswith('#'):
        return None
    try:
        url = canonical_url(raw, base)
    except ValueError:
        return None
    if _in_scope(url, scope):
        return url
    return None


def _archive_edges(reader, response, scope, indexes):
    candidates = {}
    for node in reader.links:
        caption = MENU_NUMBER.sub('', normalized(' '.join(node['text'])))
        url = _owned_url(node['attrs'].get('href'), response.url, scope)
        if not url or url == response.url:
            continue
        parts = urlsplit(url)
        collection = COLLECTION.fullmatch(caption)
        # A numeric CMS page link can identify a collection on a dedicated origin.
        # Path-scoped portals cannot establish the same ownership for opaque IDs.
        if parts.query and (urlsplit(scope).path != '/' or not collection
                            or not PAGE_LOOKUP.fullmatch(parts.query)):
            continue
        path = unquote(parts.path)
        if DOWNLOAD_PATH.search(path):
            continue
        path_words = normalized(path.replace('-', ' ').replace('_', ' ')).replace('/', ' ')
        if EXCLUDE.search(caption + ' ' + path_words):
            continue
        if url in indexes:
            priority = 0
        elif collection:
            priority = 1
        elif ARCHIVE.search(caption) or ARCHIVE.search(path_words):
            priority = 2
        elif caption in DIRECTORY:
            priority = 3
        else:
            continue
        candidates[url] = min(priority, candidates.get(url, priority))
    return sorted((priority, url) for url, priority in candidates.items())


def _dated_leads(reader, response, scope, window):
    for row in reader.rows(response.url):
        if row.get('chrome') or row.get('date_origin') != 'component_publication_time' or not row.get('date'):
            continue
        if not window[0] <= date.fromisoformat(row['date']) <= window[1]:
            continue
        title = row['caption']
        url = _owned_url(row['href'], response.url, scope)
        if url and ARCHIVE.search(normalized(title)) and not EXCLUDE.search(normalized(title)):
            yield {'url': url, 'listing_url': response.url, 'date': row['date'], 'title': title[:500],
                   'kind': 'institution_archive_lead', 'date_origin': 'component_publication_time'}


def _is_collection(reader, url):
    parts = urlsplit(url)
    slug = normalized(unquote(parts.path.rstrip('/').rsplit('/', 1)[-1]).replace('-', ' ').replace('_', ' '))
    title_allowed = (COLLECTION.fullmatch(slug) or slug == 'concursos selecoes'
                     or PAGE_LOOKUP.fullmatch(parts.query))
    for node in reader.nodes:
        if title_allowed and node['tag'] == 'title' and any(parent['tag'] == 'head' for parent in node['parents']):
            # Some collections use styled blocks for the visible title and a
            # shared document title. Only use it on a collection-shaped route.
            labels = re.split(r'\s+[|–—-]\s+', normalized(' '.join(node['text'])))
            if COLLECTION.fullmatch(labels[0]) or COLLECTION.fullmatch(labels[-1]):
                return True
        if node['tag'] not in ('h1', 'h2'):
            continue
        if any(parent['tag'] in ('nav', 'header', 'footer', 'aside') for parent in node['parents']):
            continue
        label = MENU_NUMBER.sub('', normalized(' '.join(node['text'])).partition(' | ')[0])
        if COLLECTION.fullmatch(label):
            return True
    return False


def _inspect_member_page(response, scope, window, evidence, indexes, leads):
    if not _in_scope(response.url, scope):
        raise SourceFailure('member_archive_redirect_outside_scope')
    if response.raw.startswith(DOWNLOAD_SIGNATURES):
        return []
    reader = read_member_html(response)
    evidence['pages'].append({'url': response.url, 'sha256': digest(response.raw)})
    if response.url in indexes:
        index, items = publication_index(reader, response.url, window, indexes[response.url])
        evidence.setdefault('publication_indexes', []).append(index)
    else:
        items = _dated_leads(reader, response, scope, window)
    for item in items:
        leads[item['url'], item['date']] = item
    if _is_collection(reader, response.url) or response.url in indexes:
        evidence['archive_urls'].append(response.url)
    return _archive_edges(reader, response, scope, indexes)


def _walk_member(home, scope, fetch, rule, window, evidence, result):
    indexes = {url: index for url, index in rule.get('publication_indexes', {}).items() if _in_scope(url, scope)}
    pending, visited, observed, leads = [(-1, 0, home.url, '')], set(), set(), {}
    if any(archive['kind'] == TCESP_KIND for archive in result['archive_coverage']):
        observed.add(TCESP_LANDING)
    while pending and len(visited) < MAX_PAGES:
        _, depth, url, parent = heappop(pending)
        if url in visited or url in observed:
            continue
        visited.add(url)
        try:
            response = fetch(url, parent=parent) if parent else home
            if response.url in observed:
                continue
            observed.add(response.url)
            edges = _inspect_member_page(response, scope, window, evidence, indexes, leads)
            if depth < 3:
                for priority, target in edges[:MAX_PAGES]:
                    heappush(pending, (priority, depth + 1, target, response.url))
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': url, 'kind': 'member_archive'})
    return list(leads.values())


def _coverage_gap(evidence):
    if 'filtered_publication_index' in evidence or any(
            index['state'] == 'qualified' for index in evidence.get('publication_indexes', ())):
        return 'member_other_publication_channels_unverified'
    if evidence['archive_urls']:
        return 'member_archive_window_unqualified'
    return 'member_archive_not_discovered'


def scan_member(seed, window, fetch, profile):
    """Follow scoped member links and preserve separate archive discovery and date gaps."""
    member_source = profile['member_source']
    pbh = member_source.get('directory_root') == 'bh-executive'
    rule = profile['member_discovery']
    trf5 = False
    if rule.get('trf5_administrative_editions') and member_source.get('directory_root') == 'judiciary-directory':
        from rebuild.listings.range_trf5_form import PROFILE

        trf5 = seed == PROFILE
    seconds = 50 if trf5 else PBH_MEMBER_SECONDS if pbh else MAX_SECONDS
    fetch.deadline = min(fetch.deadline, time.monotonic() + seconds)
    result = {'editions': [], 'publications': [], 'gaps': [], 'member_source': profile['member_source'],
              'archive_coverage': []}
    try:
        home, listed = _member_homepage(seed, fetch, rule)
        authority = urlsplit(listed)._replace(netloc=urlsplit(home.url).netloc).geturl()
        scope = _owner_scope(authority, rule)
    except (ValueError, OSError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'url': seed, 'kind': 'member_homepage'})
        return result
    evidence = {'kind': 'member_archive_discovery', 'scope': scope, 'pages': [], 'archive_urls': []}
    result['archive_coverage'].append(evidence)
    filtered = rule.get('date_filter_indexes', {}).get(scope)
    if filtered:
        try:
            evidence['filtered_publication_index'] = filtered_member_index(home, window, fetch, filtered)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': filtered['url'], 'kind': 'member_archive'})
    if pbh:
        from rebuild.listings.range_member_pbh import scan_pbh_member_recruitment

        scan_pbh_member_recruitment(home, scope, member_source['member_name'], window, fetch, result,
                                    channel=profile.get('shared_member_channel'))
    if rule.get('trf4_administrative_editions'):
        from rebuild.listings.range_trf4_journal import scan_trf4_editions

        scan_trf4_editions(home, window, fetch, result)
    if trf5:
        from rebuild.listings.range_trf5_diary import DIARY_HOSTS, scan_trf5_diary

        homepage_hosts = fetch.hosts
        try:
            fetch.hosts = homepage_hosts | DIARY_HOSTS
            scan_trf5_diary(home, window, fetch, result)
        finally:
            fetch.hosts = homepage_hosts
    if rule.get('trf6_administrative_notices'):
        from rebuild.listings.range_trf6_notices import HOME, LIBRARY_HOSTS, scan_trf6_notices

        if home.url == HOME:
            homepage_hosts = fetch.hosts
            try:
                fetch.hosts = homepage_hosts | LIBRARY_HOSTS
                scan_trf6_notices(home, window, fetch, result)
            finally:
                fetch.hosts = homepage_hosts
    scan_member_gazette(home, window, fetch, result)
    result['publications'].extend(_walk_member(home, scope, fetch, rule, window, evidence, result))
    reason = 'member_other_publication_channels_unverified' if len(result['archive_coverage']) > 1 else _coverage_gap(evidence)
    result['gaps'].append({'reason': reason, 'url': home.url, 'kind': 'member_archive'})
    return result
