"""Read bounded static attachment rows without executing publisher scripts."""
from datetime import date
from html.parser import HTMLParser
import re
import unicodedata


def normalized(value):
    """Normalize accents and whitespace for source-caption comparisons."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded source text required')
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', value.casefold())
                            if unicodedata.category(c) != 'Mn').split())


def dates(value):
    """Read explicit numeric dates, rejecting invalid calendar dates."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded date text required')
    found = set()
    for match in re.finditer(r'\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b', value):
        text = match.group()
        if '/' in text:
            text = '-'.join(reversed(text.split('/')))
        found.add(date.fromisoformat(text).isoformat())
    return found


class ListingHTML(HTMLParser):
    """Keep anchor text and its smallest structural row, never page-wide dates."""
    def __init__(self, text):
        if not isinstance(text, str) or not 0 < len(text) <= 3 * 1024 * 1024:
            raise ValueError('Bounded HTML body required')
        super().__init__(convert_charrefs=True)
        self.nodes, self.stack, self.links = [], [], []
        self.scripts = False
        self.unsupported_controls = False
        self.ignored = 0
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignored += 1
            self.scripts |= tag == 'script'
        if self.ignored:
            return
        if len(self.nodes) >= 20000 or len(self.stack) >= 80:
            raise ValueError('HTML element limit exceeded')
        attributes = dict(attrs)
        if len(attributes) != len(attrs):
            raise ValueError('Duplicate HTML attributes')
        self.unsupported_controls |= tag in ('button', 'form', 'iframe') or 'onclick' in attributes
        node = {'tag': tag, 'attrs': attributes, 'text': [], 'parents': list(self.stack)}
        self.nodes.append(node)
        if tag == 'a' and attributes.get('href'):
            self.links.append(node)
        if tag not in ('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'wbr'):
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.ignored:
            self.ignored -= 1
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]['tag'] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.ignored:
            for node in self.stack:
                node['text'].append(data)

    def rows(self):
        """Yield links with only a unique date in their own row or direct caption."""
        for link in self.links:
            caption = ' '.join(' '.join(link['text']).split())
            row = caption
            for parent in reversed(link['parents']):
                classes = parent['attrs'].get('class', '').lower().split()
                if (parent['tag'] in ('tr', 'li', 'p', 'article')
                        or parent['tag'] == 'div' and (set(classes) & {'row', 'document', 'item', 'publicacao', 'arquivo'}
                            or any(re.match(r'(?:files?|documents?|publications?)(?:-|$)', name) for name in classes))):
                    row = ' '.join(' '.join(parent['text']).split())
                    break
            try:
                stamps, error = dates(row), None
            except ValueError:
                stamps, error = set(), 'Invalid calendar date in attachment row'
            yield {'href': link['attrs']['href'], 'caption': caption, 'row': row[:4000],
                   'date': next(iter(stamps)) if len(stamps) == 1 else None,
                   'ambiguous_date': len(stamps) > 1,
                   'date_error': error,
                   'chrome': any(parent['tag'] in ('nav', 'header', 'footer') for parent in link['parents']),
                   'next': 'next' in link['attrs'].get('rel', '').lower().split()
                           or normalized(caption) in ('proxima', 'proximo', 'seguinte', 'next', '>')
                           or (caption.isdigit() and any(set(parent['attrs'].get('class', '').split())
                                & {'pagination', 'pager', 'pages'} for parent in link['parents']))}
