"""Read one declared official HTML body inside a supervised CPU turn."""
import json
import sys
from urllib.parse import urljoin

from .ingestion_html import scoped_html_projection
from .ingestion_attachment_dates import publication_metadata


def inspect_page(body, url, selector, evidence=None):
    """Extract bounded visible text and headings without following any links."""
    if not isinstance(selector, dict) or selector.get('title_tag', 'h1') not in ('h1', 'h2', 'h3'):
        raise ValueError('Inspection requires a declared supported title heading')
    from collectors.html_encoding import ArchivedHtmlBody, encoding_evidence
    if evidence is not None:
        body = ArchivedHtmlBody(body, evidence)
    decoding = encoding_evidence(body)
    title_tag = selector.get('title_tag', 'h1')
    projection = scoped_html_projection(body, url, selector)
    if projection is None or len(projection['text']) > 100000:
        raise ValueError('Inspection needs a bounded declared content area')
    headings, pending = [], [projection['tree']]
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            continue
        if node['tag'] == title_tag:
            headings.append(_text(node))
        pending.extend(reversed(node['children']))
    if len(headings) > 20 or any(len(value) > 2000 for value in headings):
        raise ValueError('Inspection headings exceed their bounded size')
    links = []
    _links(projection['tree'], url, links, [])
    if len(links) > 512:
        raise ValueError('Inspection links exceed the bounded container size')
    return {'text': projection['text'], 'headings': headings, 'links': links, 'encoding_evidence': decoding}


def _links(node, url, links, headings, ancestors=()):
    if isinstance(node, str) or node['tag'] in ('nav', 'header', 'footer', 'aside'):
        return
    if node['tag'] in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
        level = int(node['tag'][1])
        headings[:] = [entry for entry in headings if entry[0] < level] + [(level, _text(node))]
    if node['tag'] == 'a' and 'href' in node['attributes']:
        attrs = node['attributes']
        links.append({'url': urljoin(url, attrs['href']), 'literal': attrs['href'],
            'title': _text(node).strip(), 'type': attrs.get('type'),
            'headings': [value for _, value in headings], **publication_metadata(node, ancestors)})
    for child in node['children']:
        _links(child, url, links, headings, (*ancestors, node))


def _text(node):
    if isinstance(node, str):
        return node
    return ''.join(_text(child) for child in node['children'])


def main():
    """Emit one JSON result; the supervisor enforces the CPU deadline and process exit."""
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(5 * 1024 * 1024 + 1)
    result = inspect_page(body, sys.argv[2], json.loads(sys.argv[3]),
                          json.loads(sys.argv[4]) if len(sys.argv) == 5 else None)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
