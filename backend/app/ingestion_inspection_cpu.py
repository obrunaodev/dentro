"""Read one declared official HTML body inside a supervised CPU turn."""
import json
import sys

from .ingestion_html import scoped_html_projection


def inspect_page(body, url, selector):
    """Extract bounded visible text and headings without following any links."""
    projection = scoped_html_projection(body, url, selector)
    if projection is None or len(projection['text']) > 100000:
        raise ValueError('Inspection needs a bounded declared content area')
    headings, pending = [], [projection['tree']]
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            continue
        if node['tag'] == 'h1':
            headings.append(_text(node))
        pending.extend(reversed(node['children']))
    if len(headings) > 20 or any(len(value) > 2000 for value in headings):
        raise ValueError('Inspection headings exceed their bounded size')
    return {'text': projection['text'], 'headings': headings}


def _text(node):
    if isinstance(node, str):
        return node
    return ''.join(_text(child) for child in node['children'])


def main():
    """Emit one JSON result; the supervisor enforces the CPU deadline and process exit."""
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(5 * 1024 * 1024 + 1)
    result = inspect_page(body, sys.argv[2], json.loads(sys.argv[3]))
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
