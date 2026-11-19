"""Acquire the bounded official files required by collective role reconciliation."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.collective_homologation import reconcile
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MIB, SourceFailure

_OPEN_ANNEX = re.compile(r'^anexo [ivxlcdm]+ [–-] bloco tematico (\d+)\b')
_RESULT_ANNEX = re.compile(r'^bloco tematico (\d+): resultado definitivo da classificacao final apos a .*confirmacao')
_GENERAL = re.compile(r'^resultado definitivo da classificacao final apos a .*confirmacao.*\bedital\b')


def _sources(page, event, through):
    sources = {}
    for row in page.rows(event):
        label = normalized(row['caption'])
        if row['chrome'] or not row['date'] or row['date'] > through.isoformat():
            continue
        if opening := _OPEN_ANNEX.search(label):
            key = ('opening',int(opening[1]))
        elif results := _RESULT_ANNEX.search(label):
            key = ('result',int(results[1]))
        elif _GENERAL.search(label):
            key = ('general',0)
        else:
            continue
        url = canonical_url(row['href'],event)
        if urlsplit(url).hostname != urlsplit(event).hostname or not urlsplit(url).path.endswith('.pdf'):
            continue
        if row['date_origin'] != 'component_publication_time' or key in sources:
            raise SourceFailure('collective_role_source_ambiguous')
        sources[key] = url
    if not 1 <= len(sources) <= 25 or ('general',0) not in sources:
        raise SourceFailure('collective_role_source_inventory_incomplete')
    return sources


def _text(fetch, event, url, deadline):
    response = fetch(url,parent=event,limit=20*MIB)
    if response.status != 200 or response.url != url:
        raise SourceFailure('collective_role_source_unavailable')
    return '\n'.join(_pdf_text(response.raw,deadline))


def read_roles(page, event, through, fetch, deadline, opening_url, scoped_urls):
    """Return exact role findings from original opening and result annex documents."""
    sources = _sources(page,event,through)
    texts = {key:_text(fetch,event,url,deadline) for key,url in sources.items()}
    opening = {block:text for (kind,block),text in texts.items() if kind=='opening'}
    results = {block:text for (kind,block),text in texts.items() if kind=='result'}
    return reconcile(_text(fetch,event,opening_url,deadline),opening,texts['general',0],
                     results,[_text(fetch,event,url,deadline) for url in scoped_urls])
