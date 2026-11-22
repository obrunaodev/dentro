"""Read bounded static attachment rows without executing publisher scripts."""
from datetime import date
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import urljoin


_PUBLICATION_STAMP = re.compile(
    r'\b(?:publicacao\s*:\s*|publicad[oa]\s+n[oa]\s+'
    r'(?:dou|dom|doe|diario oficial)\s+(?:de\s+)?)'
    r'(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b')


def normalized(value):
    """Normalize accents and whitespace for source-caption comparisons."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded source text required')
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', value.casefold())
                            if unicodedata.category(c) != 'Mn').split())


def dates(value):
    """Read numeric and Portuguese dates, rejecting invalid calendar dates."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded date text required')
    found = set()
    for match in re.finditer(r'\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b', value):
        text = match.group()
        if '/' in text:
            text = '-'.join(reversed(text.split('/')))
        found.add(date.fromisoformat(text).isoformat())
    months = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
    for match in re.finditer(r'\b(\d{1,2})\s+(?:de\s+)?(' + '|'.join(months) + r')\s+(?:de\s+)?(\d{4})\b', normalized(value)):
        day, month, year = match.groups()
        found.add(date(int(year), months.index(month) + 1, int(day)).isoformat())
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
        if any(len({value for name, value in attrs if name == key}) > 1 for key in attributes):
            raise ValueError('Conflicting duplicate HTML attributes')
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

    def _component_evidence(self, link, base_url):
        caption = ' '.join(' '.join(link['text']).split())
        component = next((parent for parent in reversed(link['parents'])
                          if parent['attrs'].get('itemtype', '').endswith('/CreativeWork')
                          or parent['tag'] == 'div' and 'paragraph' in parent['attrs'].get('class', '').split()), None)
        published, date_origin, provider_id = [], 'row_text', None
        if component is None:
            return {}
        row = ' '.join(' '.join(component['text']).split())
        children = [node for node in self.nodes if any(parent is component for parent in node['parents'])]
        named = [node for node in children if node['attrs'].get('itemprop') == 'name']
        title_links = [node for node in children if node['tag'] == 'a' and node['attrs'].get('href')
                       and any(any(parent is node for parent in child['parents']) for child in named)]
        if base_url is not None:
            title_links = [node for node in title_links
                           if urljoin(base_url, node['attrs']['href']).split('#')[0] != base_url]
            if urljoin(base_url, link['attrs']['href']).split('#')[0] == base_url:
                return None
        if title_links and link is not title_links[0]:
            return None
        # Only the Docman document protocol gives data-id publisher identity.
        identifiers = {node['attrs']['data-id'] for node in children
                       if node['tag'] == 'a' and node['attrs'].get('data-id')}
        if ('docman_document' in component['attrs'].get('class', '').split()
                and len(identifiers) == 1 and re.fullmatch(r'[0-9]{1,20}', next(iter(identifiers)))):
            provider_id = {'protocol': 'docman', 'id': next(iter(identifiers))}
        if named:
            caption = ' '.join(' '.join(named[0]['text']).split())
        times = [node for node in children if node['tag'] == 'time']
        # Explicit publication semantics outrank signing dates and dateModified.
        published = [node['attrs'].get('datetime', '')[:10] for node in times
                     if node['attrs'].get('itemprop') == 'datePublished']
        if (not published and 'paragraph' in component['attrs'].get('class', '').split() and len(times) == 1
                and not times[0]['attrs'].get('itemprop')):
            published = [times[0]['attrs'].get('datetime', '')[:10]]
        if published:
            date_origin = 'component_publication_time'
        return {'row': row, 'caption': caption, 'published': published, 'date_origin': date_origin, 'provider_id': provider_id,
                'nonpublication_only': bool(times) and not published and any(node['attrs'].get('itemprop') for node in times)}

    def rows(self, base_url=None):
        """Yield links with only a unique date in their own row or direct caption."""
        if base_url is not None and not isinstance(base_url, str):
            raise ValueError('Source base URL string required')
        first_cells = {}
        for node in self.nodes:
            if node['tag'] == 'td' and node['parents'] and node['parents'][-1]['tag'] == 'tr':
                first_cells.setdefault(id(node['parents'][-1]),node)
        for link in self.links:
            caption = ' '.join(' '.join(link['text']).split())
            row = caption
            for parent in reversed(link['parents']):
                classes = parent['attrs'].get('class', '').lower().split()
                if (parent['tag'] in ('tr', 'li', 'p', 'article')
                        or parent['tag'] == 'div' and (set(classes) & {'row', 'document', 'item', 'publicacao', 'arquivo'}
                            or any(re.match(r'(?:files?|documents?|publications?)(?:-|$)', name) for name in classes))):
                    row = ' '.join(' '.join(parent['text']).split())
                    # File-icon links in a table carry their label in the first cell.
                    if parent['tag'] == 'tr' and not caption:
                        cell = first_cells.get(id(parent))
                        if cell and not any(ancestor is cell for ancestor in link['parents']):
                            caption = ' '.join(' '.join(cell['text']).split())
                    break
            evidence = self._component_evidence(link, base_url)
            if evidence is None:
                continue
            published, date_origin, provider_id = [], 'row_text', None
            if evidence:
                row, caption = evidence['row'], evidence['caption']
                published, date_origin, provider_id = evidence['published'], evidence['date_origin'], evidence['provider_id']
            if evidence and evidence['nonpublication_only']:
                stamps, error = set(), 'Publication date unavailable; component supplies only non-publication time'
            else:
                try:
                    explicit = _PUBLICATION_STAMP.findall(normalized(row)) if not published else []
                    stamps = ({date.fromisoformat(value).isoformat() for value in published}
                              if published else dates(' '.join(explicit) if explicit else row))
                    error = None
                    if explicit:
                        date_origin = 'row_publication_label'
                except ValueError:
                    stamps, error = set(), 'Invalid calendar date in attachment row'
            yield {'href': link['attrs']['href'], 'caption': caption, 'row': row[:4000],
                   'date': next(iter(stamps)) if len(stamps) == 1 else None,
                   'ambiguous_date': len(stamps) > 1,
                   'date_error': error, 'date_origin': date_origin, 'provider_id': provider_id,
                   'chrome': any(parent['tag'] in ('nav', 'header', 'footer')
                                 or any(re.search(r'(?:^|-)(?:nav|menu|navbar|navigation|footer|header)(?:-|$)', value)
                                        for value in parent['attrs'].get('class', '').split() + [parent['attrs'].get('id', '')])
                                 for parent in link['parents']),
                   'next': 'next' in link['attrs'].get('rel', '').lower().split()
                           or normalized(caption) in ('proxima', 'proximo', 'seguinte', 'next', '>')
                           or (caption.isdigit() and any(set(parent['attrs'].get('class', '').split())
                                & {'pagination', 'pager', 'pages'} for parent in link['parents']))}
