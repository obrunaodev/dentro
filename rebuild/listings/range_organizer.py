"""Discover and replay pre-opening organizer evidence from a qualified news index."""

from datetime import date
import json
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.organizer_preopening import official_announcement
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_http import Response

_LIMIT = 2 * 1024 * 1024
_GAZETTE = re.compile(r'https://www\.in\.gov\.br/(?:en/)?web/dou/-/[a-z0-9.-]+-[0-9]+')


def _candidates(response, scope):
    page = read_archive_html(response)
    links = [node['attrs'].get('href', '') for node in page.links
             if re.search(r'\b(?:banca|concurso)\b', normalized(''.join(node['text'])))]
    # Volto publishes link objects in its server-rendered state. Decode only
    # individual JSON string values and verify them against the issuer scope.
    links.extend(json.loads(value) for value in re.findall(
        r'"@id"\s*:\s*("(?:[^"\\]|\\.)*")', response.raw.decode('utf-8')))
    allowed = urlsplit(scope)
    urls = set()
    for link in links:
        try:
            url = canonical_url(link, response.url)
        except ValueError:
            continue
        part = urlsplit(url)
        if (part.netloc == allowed.netloc and part.path.startswith(allowed.path.rstrip('/') + '/')
                and not part.query and re.search(r'(?:banca|selecion\w*|contrata\w*)', part.path)
                and 'concurso' in part.path):
            urls.add(url)
    if len(urls) > 20:
        raise ValueError('organizer_news_candidate_budget_exceeded')
    return sorted(urls)


def _parse(response, scope):
    evidence = official_announcement(response, issuer_root=scope, authorized_on=date.min)
    if evidence is None:
        return None
    references = set()
    for node in read_archive_html(response).links:
        url = node['attrs'].get('href', '')
        if ('href' not in node['ambiguous_attrs'] and _GAZETTE.fullmatch(url)
                and re.search(r'\bautorizad[oa]\b', normalized(''.join(node['text'])))):
            references.add(url.replace('/en/web/', '/web/'))
    return evidence | {'authorization_urls': sorted(references)} if len(references) == 1 else None


def scan(root, window, fetch, profile):
    """Read official news candidates with no supplied contest or organizer."""
    scope = profile['news_scope']
    index = fetch(root, limit=_LIMIT)
    candidates = _candidates(index, scope)
    result = {'publications': [], 'editions': [], 'gaps': [], 'official_organizer_updates': [],
              'archive_coverage': [{'url': index.url, 'sha256': digest(index.raw)}]}
    if index.status != 200 or not candidates:
        result['gaps'].append({'reason': 'organizer_news_index_unqualified', 'url': root})
        return result
    for url in candidates:
        try:
            response = fetch(url, parent=index.url, limit=_LIMIT)
            if response.url != url:
                raise ValueError('organizer_news_redirect')
            item = _parse(response, scope)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': url, 'reason': str(error)[:240]})
            continue
        if item and window[0] <= date.fromisoformat(item['published_on']) <= window[1]:
            result['official_organizer_updates'].append(item)
    return result


def replay(payload, item, directory, scope):
    """Revalidate the index edge and exact original bytes from the saved checkpoint."""
    def captured(url, parent):
        matches = {row['sha256'] for row in payload['requests'] if row['url'] == url
                   and row['parent'] == parent and row['status'] == 200 and row['method'] == 'GET'}
        if len(matches) != 1:
            raise ValueError('organizer_capture_unavailable')
        checksum = matches.pop()
        if not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum):
            raise ValueError('organizer_capture_digest_invalid')
        raw = (directory / checksum).read_bytes()
        if len(raw) > _LIMIT or digest(raw) != checksum:
            raise ValueError('organizer_capture_digest_mismatch')
        return Response(url, raw, 200, {})

    root = payload['root_url']
    if item['url'] not in _candidates(captured(root, None), scope):
        raise ValueError('organizer_discovery_edge_unavailable')
    original = _parse(captured(item['url'], root), scope)
    if original != item:
        raise ValueError('organizer_capture_changed')
    return original
