"""Verify dated edition links on a first-party publication archive."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_archive import read_archive_html


def listing(response, day):
    """Return the dated original URL groups and any outstanding navigation evidence."""
    reader = read_archive_html(response)
    groups, files, stamps = {}, {}, set()
    next_page = False
    unverified = False
    for a in reader.nodes:
        if a['tag'] != 'a':
            continue
        label = normalized(' '.join(a['text']))
        next_page |= 'next' in a['attrs'].get('rel', '').split() or label in ('proxima', 'proxima pagina')
        if len(label) > 160 or not label:
            continue
        row = next((p for p in reversed(a['parents']) if p['tag'] in ('tr', 'li', 'article')), a)
        labelled = bool(re.search(r'\b(?:diario|edicao)\b', label))
        ds = set()
        try:
            ds = dates(re.sub(r'\b(\d{2})-(\d{2})-(\d{4})\b', r'\1/\2/\3', label)) if labelled else set()
            if len(ds) == 1:
                stamps.update(ds)
            url = canonical_url(a['attrs'].get('href'), response.url)
            if urlsplit(url).hostname != urlsplit(response.url).hostname or url == response.url:
                unverified |= day in ds
                continue
            if labelled and ds == {day}:
                groups.setdefault(id(row), set()).add(url)
            elif label in ('download (pdf)', 'baixar pdf', 'baixar (pdf)') and '.pdf' in url.lower() and dates(url) == {day}:
                files.setdefault(id(row), set()).add(url)
        except ValueError:
            unverified |= labelled and day in ds
            continue
    # Only a unique download alongside one dated title can represent the same edition.
    options = [(sorted(files[k]) + sorted(urls)) if len(files.get(k, ())) == len(urls) == 1 else [u]
               for k, urls in groups.items() for u in sorted(urls)]
    return options, unverified or next_page and not any(s < day for s in stamps)
