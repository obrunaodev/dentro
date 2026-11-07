"""Interpret scoped official-directory detail pages without deriving publisher identities."""
import re
from urllib.parse import urljoin, urlsplit

from .banks import normalized, public_url
from .html_encoding import strict_html
from .listing_records import Element, IGNORED, ListingTree, _hidden, _text
from .text_links import public_content_url


def validate_detail_reader(reader):
    """Validate a scoped detail recipe before it can establish website evidence."""
    keys = {'scope_tag', 'scope_class', 'identity_tag', 'website_label'}
    if (not isinstance(reader, dict) or set(reader) != keys
            or reader['scope_tag'] not in ('article', 'section', 'div', 'main')
            or reader['identity_tag'] not in ('h1', 'h2', 'h3')
            or not isinstance(reader['scope_class'], str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', reader['scope_class'])
            or not isinstance(reader['website_label'], str)
            or not 1 <= len(reader['website_label'].strip()) <= 160):
        raise ValueError('Invalid official directory detail reader')
    return reader


def _identity(value):
    return ' '.join(normalized(value).split())


def _visible(node, within_scope=False):
    if (node.tag in IGNORED and not (within_scope and node.tag == 'header')) or node.tag == 'aside' or _hidden(node):
        return
    yield node
    for child in node.children:
        if isinstance(child, Element):
            yield from _visible(child, within_scope)


def directory_detail_website(item, reader, detail):
    """Resolve one explicitly labeled site from matching, scoped directory evidence."""
    if not isinstance(item, dict) or not isinstance(item.get('url'), str) or not isinstance(item.get('label'), str):
        raise ValueError('Invalid directory detail item')
    reader = validate_detail_reader(reader)
    parser = ListingTree()
    parser.feed(strict_html(detail))
    scopes = [node for node in _visible(parser.root) if node.tag == reader['scope_tag']
              and reader['scope_class'] in node.attrs.get('class', '').split()]
    if len(scopes) != 1:
        raise ValueError('Directory detail institution scope is missing or conflicting')
    nodes = list(_visible(scopes[0], within_scope=True))
    identities = [_text(node) for node in nodes if node.tag == reader['identity_tag']]
    if len(identities) != 1 or _identity(identities[0]) != _identity(item['label']):
        raise ValueError('Directory detail institution identity is missing or conflicting')
    websites = {url for node in nodes if node.tag == 'a' and isinstance(node.attrs.get('href'), str)
                and _identity(_text(node)) == _identity(reader['website_label'])
                and (url := public_content_url(urljoin(item['url'], node.attrs['href']))) is not None
                and public_url(url) and url != item['url']
                and not urlsplit(url).path.lower().endswith(('.pdf', '.zip', '.xlsx', '.jpg', '.png'))}
    if len(websites) != 1:
        raise ValueError('Directory detail official website is missing or ambiguous')
    return websites.pop(), identities[0]
