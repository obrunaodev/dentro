"""Read the IFMG concurso portal as the self-run event of one approved edital."""

from datetime import datetime
import re
from urllib.parse import urlsplit

from rebuild.core.encoding import digest
from rebuild.core.urls import canonical_url
from rebuild.listings.dossier_unimontes import _body_links, _caption, _page
from rebuild.transport.http import SourceFailure


FILES = 'https://concursos.ifmg.edu.br/arquivo.php'
IDENTITY = re.compile(r'(?<![0-9])0*([1-9][0-9]{0,4})\s*/\s*((?:19|20)[0-9]{2})(?![0-9])')
CONCURSO = re.compile(r'/edital/ver/([1-9][0-9]{0,6})')


def _identities(text):
    return {(int(number), int(year)) for number, year in IDENTITY.findall(text)}


def _ancestor(node, tag, css):
    return next((parent for parent in reversed(node['parents'])
                 if parent['tag'] == tag and css in parent['attrs'].get('class', '').split()), None)


def _referral(text, host):
    # The DOU article links nothing; the approved edital has to print the portal as its own channel.
    if not re.search(r'https?://' + re.escape(host) + r'(?![a-z0-9.-])', text, re.IGNORECASE):
        raise SourceFailure('institution_portal_referral_missing')


def _concurso(listing, base, expected):
    """Return the one listed concurso page whose card names the opening's number and year."""
    found = set()
    for link, url in _body_links(listing, base):
        route, card = urlsplit(url), _ancestor(link, 'div', 'card')
        if (route.hostname == urlsplit(base).hostname and not route.query and CONCURSO.fullmatch(route.path)
                and card is not None and _identities(_caption(card)) == {(expected.number, expected.year)}):
            found.add(url)
    # Numbers repeat across campuses (two "01/2026" selections), so a shared number never resolves.
    if len(found) != 1:
        raise SourceFailure('institution_opening_ambiguous' if found else 'institution_opening_unlisted')
    return found.pop()


def _heading(listing, expected):
    headings = [_caption(node) for node in listing.nodes if node['tag'] == 'h4']
    if len(headings) != 1 or _identities(headings[0]) != {(expected.number, expected.year)}:
        raise SourceFailure('institution_opening_label_mismatch')
    return headings[0]


def _date(text):
    try:
        return datetime.strptime(text, '%d/%m/%Y').date().isoformat()
    except ValueError:
        return None


def _entry(nodes, base, concurso):
    parts = {tag: [node for node in nodes if node['tag'] == tag] for tag in ('small', 'p', 'a')}
    if any(len(found) != 1 for found in parts.values()):
        return {'issue': 'unrecognized_attachment_row'}
    title = _caption(parts['p'][0])
    if not 0 < len(title) <= 500:
        return {'issue': 'unrecognized_attachment_title'}
    entry = {'title': title, 'listed_on': _date(_caption(parts['small'][0]))}
    try:
        url = canonical_url(parts['a'][0]['attrs']['href'], base)
    except ValueError:
        return {**entry, 'issue': 'unqualified_attachment_url'}
    # The file name is an opaque digest; the path segment after the entity is the portal's concurso id.
    file = re.fullmatch(r'file=edital/[0-9]{1,6}/' + concurso + r'/[0-9a-f]{32}\.([a-z0-9]{1,5})', urlsplit(url).query)
    if url.partition('?')[0] != FILES or file is None:
        return {**entry, 'url': url, 'issue': 'unqualified_attachment_host'}
    if file[1] != 'pdf':
        return {**entry, 'url': url, 'issue': 'unsupported_attachment_format'}
    return {**entry, 'url': url, 'format': 'pdf'}


def _files(listing, base, concurso):
    """Return the rows of the "ARQUIVOS DISPONÍVEIS" tab in page order, newest first."""
    panes = [node for node in listing.nodes if node['attrs'].get('id') == 'arquivos']
    if len(panes) != 1:
        raise SourceFailure('institution_files_tab_missing')
    rows = {}
    for node in listing.nodes:
        item = _ancestor(node, 'div', 'list-group-item')
        if (node['tag'] in ('small', 'p', 'a') and item is not None
                and any(parent is panes[0] for parent in item['parents'])):
            rows.setdefault(id(item), []).append(node)
    return [_entry(nodes, base, concurso) for nodes in rows.values()]


def event(fetch, source, expected, entry):
    """Name the portal page of the one concurso that repeats the opening's number and year."""
    _referral(source['text'], urlsplit(entry['scope']).hostname)
    home, listing = _page(fetch, entry['root'], source['url'])
    page, concurso = _page(fetch, _concurso(listing, home.url, expected), home.url)
    return {'organizer': 'institution', 'reader': 'ifmg', 'id': int(CONCURSO.fullmatch(urlsplit(page.url).path)[1]),
            'url': page.url, 'title': _heading(concurso, expected),
            'receipts': [{'url': item.url, 'sha256': digest(item.raw)} for item in (home, page)]}


def inventory(fetch, url, expected):
    """Re-read the concurso page and list its files with their printed titles and dates."""
    page, listing = _page(fetch, url, None)
    _heading(listing, expected)
    concurso = CONCURSO.fullmatch(urlsplit(page.url).path)[1]
    return {'url': page.url, 'sha256': digest(page.raw)}, _files(listing, page.url, concurso)
