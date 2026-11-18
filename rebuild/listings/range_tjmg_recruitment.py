"""Read the current official TJMG recruitment status panels from its court portal."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _in_scope, read_archive_html
from rebuild.listings.range_http import SourceFailure


CATEGORIES = {
    'staff': ('concursos servidores', 'concurso de servidores'),
    'magistracy': ('concurso magistratura',),
    'extrajudicial': ('concurso extrajudicial',),
}
INDICATORS = {'em andamento': 'listed_ongoing', 'concluidos': 'listed_concluded'}
NOTICE = re.compile(r'\bedital (?:n[º°o.]?\s*)?(\d{1,6})/(\d{4})\b')
LEGACY_GROUP = re.compile(r'\bedit(?:al|ais) dos anos? [12]\d{3}(?:/| (?:e|a) )[12]\d{3}\b')


def _caption(node):
    return ' '.join(' '.join(node['text']).split())


def _linked_page(response, captions, fetch):
    home = read_archive_html(response)
    host = urlsplit(response.url).hostname
    links = {canonical_url(node['attrs']['href'], response.url) for node in home.links
             if normalized(_caption(node)) in captions}
    qualified = {url for url in links if urlsplit(url).hostname == host and _in_scope(url, f'https://{host}/portal-tjmg/')
                 and not urlsplit(url).query}
    if len(qualified) != 1 or links != qualified:
        raise SourceFailure('tjmg_recruitment_navigation_unverified')
    url = links.pop()
    found = fetch(url, parent=response.url)
    if found.url != url or found.status != 200:
        raise SourceFailure('tjmg_recruitment_page_response_unverified')
    return found


def _panel_links(reader, panel, base, status):
    scope = f'https://{urlsplit(base).hostname}/portal-tjmg/concursos-e-selecoes/'
    records = {}
    for node in reader.links:
        if not any(parent is panel for parent in node['parents']):
            continue
        title = _caption(node).removeprefix('arrow_forward ').removeprefix('arrow_forward')
        found = NOTICE.search(normalized(title))
        url = canonical_url(node['attrs']['href'], base)
        if (not _in_scope(url, scope) or urlsplit(url).query or not url.endswith('.htm')
                or 'link-detail' not in node['attrs'].get('class', '').split()
                or url in records):
            raise SourceFailure('tjmg_recruitment_panel_record_unverified')
        if found:
            record = {'title': title, 'url': url, 'identifier': f'{int(found[1])}/{found[2]}'}
        elif status == 'listed_concluded' and LEGACY_GROUP.search(normalized(title)):
            record = {'title': title, 'url': url, 'kind': 'legacy_archive_group'}
        else:
            raise SourceFailure('tjmg_recruitment_panel_record_unverified')
        if re.search(r'\b(?:anulad[oa]s?|suspens[oa]s?|cancelad[oa]s?|revogad[oa]s?)\b', normalized(title)):
            record['scope_flag'] = 'caption_requires_status_review'
        records[url] = record
    if not 1 <= len(records) <= 100:
        raise SourceFailure('tjmg_recruitment_panel_empty_or_unbounded')
    return records


def recruitment_panels(response):
    """Bind current portal status labels to the exact official editais they contain."""
    reader = read_archive_html(response)
    panels = {}
    for heading in reader.nodes:
        attrs = heading['attrs']
        if attrs.get('role') != 'tab' or 'collapsible-header' not in attrs.get('class', '').split():
            continue
        label = normalized(_caption(heading)).removesuffix(' expand_more')
        status = INDICATORS.get(label)
        if status is None:
            continue
        controls = attrs.get('aria-controls')
        matches = [node for node in reader.nodes if node['attrs'].get('role') == 'tabpanel'
                   and node['attrs'].get('id') == controls and controls is not None
                   and node['attrs'].get('aria-labelledby') == attrs.get('id')]
        if len(matches) != 1 or status in panels:
            raise SourceFailure('tjmg_recruitment_panel_controls_unverified')
        panels[status] = _panel_links(reader, matches[0], response.url, status)
    if set(panels) != set(INDICATORS.values()) or panels['listed_ongoing'].keys() & panels['listed_concluded'].keys():
        raise SourceFailure('tjmg_recruitment_panel_status_unverified')
    return {key: list(values.values()) for key, values in panels.items()}


def scan_tjmg_recruitment(root, landing, fetch, result):
    """Retain independent recruitment status evidence and scoped coverage gaps."""
    home = fetch(root)
    if home.url != landing:
        raise SourceFailure('tjmg_recruitment_home_redirect_unverified')
    index = _linked_page(home, ('concursos e selecoes',), fetch)
    for category, captions in CATEGORIES.items():
        try:
            response = _linked_page(index, captions, fetch)
            rows = recruitment_panels(response)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': index.url, 'kind': 'tjmg_recruitment_index',
                                   'category': category})
            continue
        result['archive_coverage'].append({'kind': 'tjmg_recruitment_status_index', 'status': 'observed',
                                           'category': category, 'url': response.url, 'listing_urls': [response.url],
                                           'sha256': digest(response.raw), 'basis': 'current_portal_panel', 'panels': rows})
