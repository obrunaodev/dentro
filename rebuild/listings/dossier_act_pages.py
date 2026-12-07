"""Read the referral text and links of a retained approved act whose original is a publisher page."""

import json
import re
from urllib.parse import urlsplit

from rebuild.core.html import ListingHTML
from rebuild.listings import range_pbh_recruitment as pbh, source_sigpub as sigpub, source_sp_doe as sp_doe
from rebuild.transport.http import Response, SourceFailure


SIGPUB_ARTICLE = re.compile(r'/[a-z0-9-]{1,80}/materia/[0-9A-Za-z]{1,32}')


def _text(node):
    return ' '.join(' '.join(node['text']).split())


def _classes(node):
    return node['attrs'].get('class', '').split()


def _sp_doe(url, raw):
    # The public page is a script shell; the accepted original is the API record that names this page's slug.
    data = json.loads(raw)
    if (not isinstance(data, dict) or not isinstance(data.get('slug'), str) or sp_doe.PUBLIC + data['slug'] != url
            or not isinstance(data.get('content'), str)):
        raise SourceFailure('approved_act_original_identity_mismatch')
    page = ListingHTML('<div>' + data['content'] + '</div>')
    return _text(page.nodes[0]), [link['attrs']['href'] for link in page.links]


def _pbh(raw):
    # Only the concurso item: the portal menus alone carry hundreds of unrelated links.
    page = ListingHTML(raw.decode())
    items = {id(item): item for node in page.nodes if 'lbl-licitacao' in _classes(node)
             for item in [next((parent for parent in reversed(node['parents'])
                                if parent['tag'] == 'div' and 'item' in _classes(parent)), None)]
             if item is not None and any('view-id-view_noticia_pbh' in _classes(parent) for parent in item['parents'])}
    if len(items) != 1:
        raise SourceFailure('approved_act_page_content_unrecognized')
    item, = items.values()
    hrefs = [link['attrs']['href'] for link in page.links if any(parent is item for parent in link['parents'])]
    return _text(item), hrefs


def read(url, raw):
    """Return the visible text and literal links of a recognized official page original."""
    route = urlsplit(url)
    if url.startswith(sp_doe.PUBLIC):
        text, hrefs = _sp_doe(url, raw)
    elif route.hostname == urlsplit(pbh.HOME).hostname and pbh.DETAIL.fullmatch(route.path):
        text, hrefs = _pbh(raw)
    elif route.hostname == sigpub._HOST and SIGPUB_ARTICLE.fullmatch(route.path):
        text, hrefs = sigpub.original_text(Response(url, raw, 200, {}), url), []
    else:
        raise SourceFailure('approved_act_referral_representation_unsupported')
    if not text:
        raise SourceFailure('approved_act_original_text_missing')
    return text, hrefs
