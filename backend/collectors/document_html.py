"""Extract visible document text and source-local link context from HTML."""
from html.parser import HTMLParser

class DocumentHTML(HTMLParser):
    def __init__(self, scoped_class=None, scoped_tag=None):
        super().__init__(convert_charrefs=True)
        self.parts, self.links, self.labeled_links = [], [], []
        self.ignored = 0
        self.anchor, self.anchor_text = None, []
        self.continuation_links, self.anchor_continuation = [], False
        self.scoped_class, self.scope_depth, self.scope_found = scoped_class, 0, False
        self.scoped_tag = scoped_tag
        self.blocks, self.link_contexts = [], {}
        self.headings, self.heading_parts = [], None
        self.navigation_depth = 0
        self.navigation_links = set()
        self.anchor_navigation = False

    def handle_starttag(self, tag, attrs):
        if tag in ('nav', 'footer'):
            self.navigation_depth += 1
        attributes = dict(attrs)
        scope_tag = self.scoped_tag if self.scoped_tag else 'div'
        if self.scoped_class or self.scoped_tag:
            matches = self.scoped_class is None or self.scoped_class in attributes.get('class', '').split()
            if tag == scope_tag and matches and not self.scope_depth:
                self.scope_depth, self.scope_found = 1, True
            elif not self.scope_depth:
                return
            elif tag == scope_tag:
                self.scope_depth += 1
        if tag in ('iframe', 'embed', 'object'):
            href = attributes.get('data' if tag == 'object' else 'src')
            if href:
                self.labeled_links.append((href, attributes.get('title', 'Documento oficial')))
        if tag in ('script', 'style', 'noscript'):
            self.ignored += 1
        if tag in ('h1', 'h2', 'h3'):
            self.heading_parts = []
        if tag in ('p', 'div', 'article', 'li', 'tr'):
            self.blocks.append({'tag': tag, 'text': [], 'links': []})
        if tag == 'a':
            href = dict(attrs).get('href')
            if href:
                self.links.append(href)
                self.anchor, self.anchor_text = href, []
                self.anchor_navigation = bool(self.navigation_depth)
                self.anchor_continuation = ('next' in attributes.get('rel', '').split()
                    or {'next', 'page-numbers'} <= set(attributes.get('class', '').split()))
        if tag in ('p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if self.navigation_depth and tag in ('nav', 'footer'):
            self.navigation_depth -= 1
            return
        if (self.scoped_class or self.scoped_tag) and not self.scope_depth:
            return
        if tag == 'a' and self.anchor is not None:
            self.labeled_links.append((self.anchor, ' '.join(''.join(self.anchor_text).split())))
            if self.anchor_navigation:
                self.navigation_links.add(len(self.labeled_links) - 1)
            if self.anchor_continuation:
                self.continuation_links.append(self.labeled_links[-1])
            for block in self.blocks:
                block['links'].append(len(self.labeled_links) - 1)
            self.anchor, self.anchor_text = None, []
        if tag in ('script', 'style', 'noscript') and self.ignored:
            self.ignored -= 1
        if tag in ('h1', 'h2', 'h3') and self.heading_parts is not None:
            self.headings.append(' '.join(''.join(self.heading_parts).split()))
            self.heading_parts = None
        if tag in ('p', 'div', 'tr', 'li', 'h1', 'h2', 'h3'):
            self.parts.append('\n')
        if self.blocks and tag == self.blocks[-1]['tag']:
            block = self.blocks.pop()
            context = ' '.join(' '.join(block['text']).split())
            if 20 <= len(context) <= 1800:
                for index in block['links']:
                    self.link_contexts.setdefault(index, context)
        if (self.scoped_class or self.scoped_tag) and tag == (self.scoped_tag if self.scoped_tag else 'div'):
            self.scope_depth -= 1

    def handle_data(self, text):
        if self.navigation_depth:
            if self.anchor is not None:
                self.anchor_text.append(text)
            return
        if not self.navigation_depth and not self.ignored and (not (self.scoped_class or self.scoped_tag) or self.scope_depth):
            self.parts.append(text)
            if self.heading_parts is not None:
                self.heading_parts.append(text)
            for block in self.blocks:
                block['text'].append(text)
            if self.anchor is not None:
                self.anchor_text.append(text)
