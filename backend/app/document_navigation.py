"""Recheck old extracted links against immutable HTML before expanding their queued work."""
import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urldefrag, urljoin

from collectors.document_html import DocumentHTML
from collectors.sources import LIMIT


def navigation_only_link(document, url):
    """Reject only links proven to occur in navigation and nowhere in the document body."""
    if not isinstance(document, dict) or not isinstance(url, str):
        raise ValueError('Invalid document navigation evidence')
    if document.get('media_type') != 'text/html' or not document.get('archive_key'):
        return False
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))).resolve()
    path = (root / document['archive_key']).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Document archive escapes storage root')
    try:
        stamp = path.stat()
    except FileNotFoundError:
        return False
    return urldefrag(url)[0] in _navigation_urls(str(path), document['url'], stamp.st_mtime_ns, stamp.st_size)


@lru_cache(maxsize=128)
def _navigation_urls(path, base, modified, size):
    if size > LIMIT:
        return frozenset()
    from collectors.documents import decode_html
    with Path(path).open('rb') as stream:
        body = stream.read(LIMIT + 1)
    if len(body) > LIMIT:
        return frozenset()
    parser = DocumentHTML()
    parser.feed(decode_html(body)[0])
    navigation, content = set(), set()
    for index, (href, _) in enumerate(parser.labeled_links):
        try:
            target = urldefrag(urljoin(base, href))[0]
        except ValueError:
            continue
        (navigation if index in parser.navigation_links else content).add(target)
    return frozenset(navigation - content)
