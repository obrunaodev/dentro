"""Read a Unimontes department page as the self-run event of one approved edital."""

import re
from urllib.parse import urlsplit

from rebuild.blind.handoff import _StaticHandoffHTML
from rebuild.core.encoding import digest
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.transport.http import SourceFailure


DOCUMENT_HOSTS = ('concurso.unimontes.br', 'unimontes.br')
EDITAL = re.compile(r'\bedital (?:n[o.º°]*\s*)?0*([1-9][0-9]{0,3})(?:\s*/\s*((?:19|20)[0-9]{2}))?')


def _page(fetch, url, parent):
    fetch.grant(url)
    response = fetch(url, parent=parent)
    if response.url != url:
        raise SourceFailure('institution_directory_redirect_unqualified')
    if response.headers.get('content-type', '').partition(';')[0].lower() != 'text/html':
        raise SourceFailure('institution_directory_media_unverified')
    return response, _StaticHandoffHTML(response.raw.decode('utf-8'))


def _body_links(listing, base):
    for link in listing.links:
        if any(parent['tag'] in ('nav', 'header', 'footer') for parent in link['parents']):
            continue
        try:
            yield link, canonical_url(link['attrs']['href'], base)
        except ValueError:
            continue


def _caption(node):
    return ' '.join(' '.join(node['text']).split())


def _department(home, listing, text):
    """Pick the one home-page department whose name the edital heading prints."""
    # PDF extraction can split a word ("COLETIV A"), so names are compared without spaces.
    heading = normalized(text[:3000]).replace(' ', '')
    heading = heading[:heading.find('oreitor')] if 'oreitor' in heading else heading
    names = {}
    for link, url in _body_links(listing, home.url):
        name, route = _caption(link), urlsplit(url)
        segment = route.path.strip('/')
        if (normalized(name).startswith('departamento de ') and route.hostname == urlsplit(home.url).hostname
                and not route.query and segment and '/' not in segment):
            key = normalized(name).replace(' ', '')
            names.setdefault(key, set()).add((f'https://{route.hostname}/{segment}/', name))
    found = [key for key in names if key in heading]
    found = [key for key in found if not any(key != other and key in other for other in found)]
    if len(found) != 1 or len(names[found[0]]) != 1:
        raise SourceFailure('institution_department_unidentified')
    return next(iter(names[found[0]]))


def _editais(text, year):
    return {(int(number), int(stated or year)) for number, stated in EDITAL.findall(normalized(text))}


def documents(listing, base, expected):
    """Return the edital's rows: the run of listed uploads that ends at its exact approved opening."""
    rows = [(url, _caption(item)) for link, url in _body_links(listing, base)
            if urlsplit(url).path.startswith('/wp-content/uploads/')
            and (item := next((parent for parent in reversed(link['parents']) if parent['tag'] == 'li'), None))]
    openings = [index for index, (url, _) in enumerate(rows) if url == expected.gazette]
    if len(openings) != 1:
        raise SourceFailure('institution_opening_backlink_ambiguous' if openings else
                            'institution_opening_backlink_missing')
    edital = {(expected.number, expected.year)}
    end = start = openings[0]
    if _editais(rows[end][1], expected.year) != edital:
        raise SourceFailure('institution_opening_label_mismatch')
    # Newest first: rows above the opening belong to it until one names another edital; the
    # rows below it are earlier concursos of the same department (Ciências Agrárias, 03/2014).
    while start and _editais(rows[start - 1][1], expected.year) <= edital:
        start -= 1
    return rows[start:end + 1]


def event(fetch, source, expected, entry):
    """Name the department page that lists the exact approved opening as its self-run event."""
    home, listing = _page(fetch, entry['root'], source['url'])
    url, title = _department(home, listing, source['text'])
    page, department = _page(fetch, url, home.url)
    documents(department, page.url, expected)
    return {'organizer': 'institution', 'reader': 'unimontes', 'id': f'{expected.number}/{expected.year}',
            'url': page.url, 'title': title,
            'receipts': [{'url': item.url, 'sha256': digest(item.raw)} for item in (home, page)]}


def _entry(url, title):
    found = dates(title)
    entry = {'title': title[:500], 'listed_on': found.pop() if len(found) == 1 else None, 'url': url}
    route = urlsplit(url)
    if route.hostname not in DOCUMENT_HOSTS:
        return {**entry, 'issue': 'unqualified_attachment_host'}
    if not route.path.lower().endswith('.pdf'):
        return {**entry, 'issue': 'unsupported_attachment_format'}
    return {**entry, 'format': 'pdf'}


def inventory(fetch, url, expected):
    """Re-read the event page and list the edital's documents with their printed titles and dates."""
    page, listing = _page(fetch, url, None)
    rows = documents(listing, page.url, expected)
    return {'url': page.url, 'sha256': digest(page.raw)}, [_entry(url, title) for url, title in rows]
