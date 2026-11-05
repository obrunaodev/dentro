"""Select one explicitly evidenced opening PDF without granting it document ownership."""
import json
import re
import sys
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from collectors.banks import normalized, public_url
from collectors.html_encoding import ArchivedHtmlBody
from .ingestion_html import scoped_html_projection
from .ingestion_opening_header import dated_notice_header


def opening_pdf_link(body, url, selector, encoding):
    """Bind a unique opening link to its exact bounded row and immutable HTML scope."""
    if not isinstance(body, bytes) or not isinstance(url, str) or not public_url(url):
        raise ValueError('Opening preview requires original public HTML')
    projection = scoped_html_projection(ArchivedHtmlBody(body, encoding), url, selector)
    if projection is None or len(projection['text']) > 100000:
        raise ValueError('Opening preview requires one bounded declared content area')
    links, pending, heading, gazette = [], [(projection['tree'], (), ())], '', False
    while pending:
        node, ancestors, locator = pending.pop()
        if isinstance(node, str):
            continue
        if re.fullmatch('h[1-6]', node['tag']):
            heading = normalized(_text(node)).strip()
        if node['tag'] == 'a' and 'href' in node['attributes']:
            literal = node['attributes']['href']
            target = urljoin(url, literal)
            if public_url(target) and (urlsplit(target).path.casefold().endswith('.pdf')
                                       or node['attributes'].get('type') == 'application/pdf'):
                row = _opening_row(ancestors)
                if row is not None:
                    if any(re.search(r'\bdiario (?:oficial|da justica|do legislativo)\b', value)
                           for value in (normalized(_text(node)), heading, normalized(row['text']))):
                        gazette = True
                        continue
                    links.append({'url': target, 'literal': literal, 'label': _text(node),
                                  'row_text': row['text'], 'row_locator': list(row['locator']),
                                  'anchor_locator': list(locator), 'published_on': row['published_on'],
                                  'dated_header': row['dated_header']})
        if len(links) > 16:
            raise ValueError('Opening PDF preview has too many candidate links')
        pending.extend((child, (*ancestors, (node, locator)), (*locator, index))
                       for index, child in reversed(list(enumerate(node['children']))))
    if len(links) != 1:
        return {'state': 'unconfirmed', 'reason': 'gazette_unit_relationship_unconfirmed' if gazette else 'unique_opening_pdf_link_unconfirmed'}
    return {'state': 'pending', 'link': links[0]}


def _opening_row(ancestors):
    for node, locator in reversed(ancestors):
        if node['tag'] not in ('li', 'tr', 'article', 'p'):
            continue
        text = _text(node, own=True).strip(' \t\r\n,–—-')
        if not text or len(text) > 2000:
            continue
        dated = re.fullmatch(r'(\d{2}/\d{2}/\d{4}):\s*(.+)', text, re.S)
        published, label = None, text
        if dated is not None:
            try:
                published = datetime.strptime(dated[1], '%d/%m/%Y').date().isoformat()
            except ValueError:
                continue
            label = dated[2]
        header = dated_notice_header(label)
        if header is not None or normalized(label) in ('edital de abertura', 'edital de abertura do concurso publico'):
            return {'text': text, 'locator': locator, 'published_on': published, 'dated_header': header}
    return None


def _text(node, own=False):
    if isinstance(node, str):
        return node
    if own and node['tag'] in ('ul', 'ol', 'table', 'a'):
        return ''
    return ''.join(_text(child, own) for child in node['children'])


def main():
    """Inspect one archived HTML scope inside the existing bounded CPU supervisor."""
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(5 * 1024 * 1024 + 1)
    from .ingestion_inspection_cpu import inspect_page
    selector, encoding = json.loads(sys.argv[3]), json.loads(sys.argv[4])
    result = {'opening': opening_pdf_link(body, sys.argv[2], selector, encoding),
              'content': inspect_page(body, sys.argv[2], selector, encoding)}
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
