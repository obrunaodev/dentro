"""Follow a bounded official HTML link graph from one frozen directory root."""
from collections import Counter
from datetime import datetime, timezone, timedelta
from graphlib import TopologicalSorter
from html.parser import HTMLParser
import http.client
from pathlib import Path
import re
import sys
import time
from urllib.parse import unquote, urljoin

from rebuild.events.transport import fetch
from rebuild.institutions.source import decode, MAX_RESPONSE
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url

# The C1 parser also runs as a standalone command and imports its sibling modules.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.normalize import EvidenceHTML

ROOTS = Path(__file__).resolve().parents[2] / 'docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json'
KIND = 'authorization_without_banca'
SECONDS, HOST_PAGES, TOTAL_BYTES = 90, 14, 8 * 1024 * 1024


def directory(policy):
    """Resolve only a frozen institution directory and its finite reviewed descendants."""
    if not isinstance(policy, dict) or policy.get('qualification_kind') != KIND or policy.get('version') != 1:
        raise ValueError('Expected authorization policy v1')
    if not re.fullmatch('[a-z0-9-]{1,120}', policy['route_key']):
        raise ValueError('Bounded route key required')
    docs = policy['documents']
    if not isinstance(docs, dict) or not 3 <= len(docs) <= 16:
        raise ValueError('Expected 3..16 authorization sources')
    manifest = decode(ROOTS.read_bytes())
    anchors = [s for s in manifest['roots'] if s['id'] == policy['directory_root'] and s['kind'] == 'institution_directory']
    if len(anchors) != 1 or docs.get('directory') != {'medium': 'html'}:
        raise ValueError('Exactly one frozen institutional directory anchor required')
    graph = {}
    for key, spec in sorted(docs.items()):
        if not re.fullmatch('[a-z][a-z0-9-]{0,40}', key) or not isinstance(spec, dict) or spec['medium'] not in ('html', 'frame', 'pdf'):
            raise ValueError('Invalid authorization source')
        if key == 'directory':
            graph[key] = []
            continue
        parent = spec['parent']
        if parent not in docs or docs[parent]['medium'] == 'pdf':
            raise ValueError('Missing official link parent')
        if not isinstance(spec['label'], str) or not 1 <= len(spec['label']) <= 250:
            raise ValueError('Expected a bounded link label or frame name')
        parsed = source_url(spec['url_scope'])
        if parsed.query:
            raise ValueError('Use an origin and path scope for each selector')
        graph[key] = [parent]
    return anchors[0]['url'], tuple(TopologicalSorter(graph).static_order())


class Frames(HTMLParser):
    """Read the document frame in a legacy gazette viewer without executing its scripts."""
    def __init__(self, raw):
        super().__init__()
        self.frames = []
        self.feed(raw.decode('iso-8859-1'))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'frame':
            if len(dict(attrs)) != len(attrs) or len(self.frames) >= 16:
                raise ValueError('Ambiguous or excessive viewer frames')
            self.frames.append(dict(attrs))


def _target(base, page, spec):
    if isinstance(page, Frames):
        hrefs = [f['src'] for f in page.frames if f.get('name') == spec['label']]
    else:
        rows = [r for r in page.elements if r['tag'] == 'a' and ' '.join(' '.join(r['parts']).split()) == spec['label']]
        if any(r['ambiguous'] for r in rows):
            raise ValueError('Ambiguous HTML link attributes')
        hrefs = [r['attrs']['href'] for r in rows if r['attrs'].get('href')]
    scope = source_url(spec['url_scope'])
    matches = set()
    for href in hrefs:
        url = urljoin(base, href)
        # Two directory links advertise HTTP. Upgrade the same destination before any request.
        if url.startswith('http://'):
            url = 'https://' + url[len('http://'):]
        parsed = source_url(url)
        path = unquote(parsed.path)
        if '\\' in path or set(path.split('/')) & {'.', '..'} or path != unquote(path):
            raise ValueError('Ambiguous link path')
        if parsed.netloc == scope.netloc and (path == scope.path or path.startswith(scope.path.rstrip('/') + '/')):
            matches.add(url)
    if len(matches) != 1:
        raise ValueError('No unique official link within the approved destination scope')
    return matches.pop()


def _receipt(record, url, spec):
    fields = {'raw', 'requested_url', 'url', 'hops', 'content_type', 'retrieved_at', 'sha256'}
    if (not isinstance(record, dict) or set(record) != fields or record['requested_url'] != url or record['url'] != url
            or record['hops'] != [{'url': url, 'status': 200}]):
        raise ValueError('Authorization capture requires the derived URL and a direct HTTP 200 receipt')
    raw = record['raw']
    if (not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_RESPONSE or digest(raw) != record['sha256']
            or record['content_type'] != ('application/pdf' if spec['medium'] == 'pdf' else 'text/html')):
        raise ValueError('Authorization source length, digest or media type differs')
    stamp = datetime.fromisoformat(record['retrieved_at'])
    if stamp.utcoffset() != timedelta(0) or stamp > datetime.now(timezone.utc) + timedelta(seconds=30):
        raise ValueError('A nonfuture UTC retrieval time is required')
    if spec['medium'] == 'html':
        return EvidenceHTML(raw.decode('utf-8'))
    if spec['medium'] == 'frame':
        return Frames(raw)
    return None


def _walk(policy, read):
    root, order = directory(policy)
    docs, records, pages, gaps = policy['documents'], {}, {}, []
    per_host, seen, size = Counter(), set(), 0
    for key in order:
        spec = docs[key]
        try:
            if key == 'directory':
                url = root
            else:
                parent = spec['parent']
                if parent not in pages:
                    raise ValueError('Official parent unavailable')
                url = _target(records[parent]['url'], pages[parent], spec)
            host = source_url(url).hostname
            per_host[host] += 1
            if url in seen or per_host[host] > HOST_PAGES or size >= TOTAL_BYTES:
                raise ValueError('Duplicate source or acquisition budget exceeded')
            seen.add(url)
            # A connection can fail after transferring part of its body. Reserve the full
            # request allowance until the actual length is known.
            allowance = min(MAX_RESPONSE, TOTAL_BYTES - size)
            size += allowance
            record = read(key, url, allowance)
            raw = record['raw']
            if not isinstance(raw, bytes) or not 0 < len(raw) <= allowance:
                raise ValueError('Authorization response exceeds remaining byte budget')
            size -= allowance - len(raw)
            page = _receipt(record, url, spec)
            records[key], pages[key] = record, page
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as error:
            gaps.append({'source': key, 'reason': str(error)[:240]})
    return records, pages, gaps


def acquire(policy, *, fetcher=fetch, seconds=SECONDS):
    """Fetch only links discovered in a verified parent body within the shared time budget."""
    if not callable(fetcher) or type(seconds) is not int or not 1 <= seconds <= SECONDS:
        raise ValueError('Expected a bounded capture deadline')
    deadline = time.monotonic() + seconds
    def read(key, url, remaining_bytes):
        if time.monotonic() >= deadline:
            raise TimeoutError('Capture deadline exhausted')
        return fetcher(url, [url], deadline, max_bytes=remaining_bytes)
    records, _, gaps = _walk(policy, read)
    return records, gaps


def replay(policy, captures):
    """Re-derive every origin from retained bytes before accepting its receipt."""
    if not isinstance(captures, dict) or not captures.keys() <= policy['documents'].keys():
        raise ValueError('Unexpected retained authorization sources')
    return _walk(policy, lambda key, url, remaining_bytes: captures[key])
