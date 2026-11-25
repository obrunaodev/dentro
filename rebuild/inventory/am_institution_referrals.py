"""Expose exact official Amazonas portal referrals reported by municipal authorities."""

from functools import lru_cache
import gzip
import json
from pathlib import Path
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.scout_organizer import _text


_FILE = Path(__file__).with_name('am-institution-referrals.json.gz')


def mastheads(page, root):
    """Read compact headings grouped inside a link to the same site's homepage."""
    found = {}
    for node in page.nodes:
        if node['tag'] not in ('h1', 'h2'):
            continue
        link = next((p for p in reversed(node['parents']) if p['tag'] == 'a'), None)
        if not link or id(link) in found or not link['attrs'].get('href'):
            continue
        try:
            destination = urlsplit(canonical_url(link['attrs']['href'], root))
        except ValueError:
            continue
        if (destination.hostname != urlsplit(root).hostname or destination.query
                or destination.path != '/' or not 0 < len(_text(link)) <= 200):
            continue
        found[id(link)] = normalized(_text(link))
    return list(found.values())


@lru_cache(maxsize=1)
def _rows():
    with gzip.open(_FILE) as stream:
        raw = stream.read(256*1024 + 1)
    if len(raw) > 256*1024:
        raise ValueError('Municipal directory capture exceeds its size limit')
    return json.loads(raw)


def leads(scope):
    """Return a government-origin lead and its exact municipal association witnesses."""
    if not isinstance(scope, str) or not scope.startswith(('municipal:executive:13:', 'municipal:legislative:13:')):
        return []
    return [row for row in _rows() if row['scope'] == scope]
