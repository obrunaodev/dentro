"""Read the official CLIC contest directory without treating validity dates as act dates."""
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.source_sinj_archive import _body
from rebuild.listings.range_http import retain


def _text(node):
    return ' '.join(' '.join(node['text']).split())


def _contests(index, url):
    tables = [node for node in index.nodes if node['tag'] == 'table'
              and 'edital no doc' in normalized(_text(node))]
    if len(tables) != 1:
        raise ValueError('CLIC contest index table missing or ambiguous')
    rows = [node for node in index.nodes if node['tag'] == 'tr'
            and any(parent is tables[0] for parent in node['parents'])]
    header, *entries = rows
    columns = [cell for cell in index.nodes if cell['tag'] in ('td','th')
               and cell['parents'] and cell['parents'][-1] is header]
    headings = [normalized(_text(cell)) for cell in columns]
    if any(headings.count(name) != 1 for name in ('carreira','edital no doc','pagina do organizador')):
        raise ValueError('CLIC contest index columns changed')
    for row in entries:
        cells = [cell for cell in index.nodes if cell['tag'] == 'td'
                 and cell['parents'] and cell['parents'][-1] is row]
        if len(cells) != len(headings):
            raise ValueError('CLIC contest index row does not match its header')
        links = {}
        for name in ('edital no doc','pagina do organizador'):
            cell = cells[headings.index(name)]
            links[name] = sorted({canonical_url(link['attrs']['href'],url) for link in index.links
                                  if any(parent is cell for parent in link['parents'])})
        yield {'career':_text(cells[headings.index('carreira')]), 'opening_refs':links['edital no doc'],
               'organizer_refs':links['pagina do organizador']}


def scan(root, caption, evidence_dir, deadline, fetch):
    """Return retained directory rows as leads requiring independent act verification."""
    raw = _body(root,fetch,deadline)
    page = ListingHTML(raw.decode('utf-8'))
    targets = {canonical_url(anchor['attrs']['href'],root) for anchor in page.links
               if normalized(_text(anchor)) == normalized(caption)}
    if len(targets) != 1 or urlsplit(next(iter(targets))).hostname != urlsplit(root).hostname:
        raise ValueError('CLIC contest index referral missing or ambiguous')
    target = targets.pop()
    index = _body(target,fetch,deadline)
    return {'root_sha256':retain(evidence_dir,raw),'index_url':target,
            'index_sha256':retain(evidence_dir,index),
            'leads':list(_contests(ListingHTML(index.decode('utf-8')),target))}
