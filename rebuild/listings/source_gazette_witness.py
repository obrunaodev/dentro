"""Verify a shared gazette by a named publisher entry in an advertised edition."""

from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain
from rebuild.listings.source_discovery_worker import DirectoryLinks


def names_from_index(text):
    """Read the named authorities and page numbers in a gazette table of contents."""
    names = set()
    for line in text.splitlines():
        match = re.fullmatch(r'((?:prefeitura municipal|camara municipal) de .+?)\s*\.{5,}\s*([1-9][0-9]*)',
                             normalized(line))
        if match:
            names.add((match[1], int(match[2])))
    return names


def qualify(route, today, evidence, deadline, fetch):
    """Find the exact issuer in a recently advertised original edition."""
    root = route['search_url']
    index = fetch(root, deadline)
    if index.status != 200 or index.url != root:
        raise ValueError('Official gazette index unavailable')
    captured = urlsplit(route['edition_url'])
    options = {}
    for _, link in DirectoryLinks(index.raw.decode()).links:
        parts = urlsplit(link)
        if (parts.scheme == 'https' and parts.netloc == captured.netloc
                and parts.path.startswith('/upload/') and parts.path.endswith('.pdf') and not parts.query):
            options.setdefault(canonical_url(link, root), None)
    if route['edition_url'] in options:
        options = {route['edition_url']: None} | options
    for edition_url in list(options)[:5]:
        try:
            edition = fetch(edition_url, deadline)
            day = _verified_day(edition, edition_url, route['label'], today, deadline)
        except (OSError, ValueError) as error:
            failure = str(error)
            continue
        return root, {**route, 'root': root, 'verification': 'official_gazette_names_publisher',
                      'listing_sha256': retain(evidence, index.raw), 'original_url': edition_url,
                      'original_sha256': retain(evidence, edition.raw), 'edition_day': day}
    raise ValueError(failure if options else 'No exact publisher PDF is advertised')


def _verified_day(edition, url, label, today, deadline):
    if edition.status != 200 or edition.url != url:
        raise ValueError('Witness edition unavailable')
    pages = _pdf_text(edition.raw, deadline)
    stamped = dates('\n'.join(pages[0].splitlines()[:7]))
    witnesses = names_from_index('\n'.join(pages[:4]))
    if (len(stamped) != 1 or not any(
            name == normalized(label) and 1 <= page <= len(pages) for name, page in witnesses)):
        raise ValueError('Issuer or date is missing from the original gazette witness')
    day, = stamped
    if not 0 <= (today - date.fromisoformat(day)).days <= 30:
        raise ValueError('Official gazette witness is stale')
    return day
