"""Read literal document addresses embedded in HTML without executing page scripts."""
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from .banks import public_url
from .protocols import Links


def embedded_pdf_url(url):
    """Resolve a literal PDF address in a viewer query without inventing a document route."""
    if not isinstance(url, str) or not public_url(url):
        raise ValueError('Invalid publication URL')
    if urlsplit(url).path.lower().endswith('.pdf'):
        return url
    candidates = set()
    for key, value in parse_qsl(urlsplit(url).query, max_num_fields=100):
        if key.casefold() not in ('file', 'url', 'pdf', 'document'):
            continue
        candidate = urljoin(url, value).split('#')[0]
        if public_url(candidate) and urlsplit(candidate).path.lower().endswith('.pdf'):
            candidates.add(candidate)
    # Ambiguous viewers must remain visible instead of selecting an arbitrary attachment.
    return candidates.pop() if len(candidates) == 1 else url


def excluded_publication(value, terms):
    """Match exclusion words without rejecting unrelated names that merely contain their letters."""
    from .banks import normalized
    if not isinstance(value, str) or not isinstance(terms, (list, tuple)) or any(not isinstance(term, str) for term in terms):
        raise ValueError('Invalid publication exclusion')
    text = normalized(value)
    return any(re.search(r'(?<![a-z0-9])' + re.escape(normalized(term)) + r'(?![a-z0-9])', text) for term in terms)


class ResourceFields(HTMLParser):
    """Capture only observed resource attributes; never evaluate JavaScript or construct endpoints."""
    def __init__(self, scope_tag=None, scope_class=None):
        super().__init__()
        self.resources = []
        self.scope_tag = scope_tag if scope_tag is not None else 'div' if scope_class is not None else None
        self.scope_class, self.scope_depth = scope_class, 0

    def handle_starttag(self, tag, attributes):
        if self.scope_tag:
            matches = self.scope_class is None or self.scope_class in dict(attributes).get('class', '').split()
            if tag == self.scope_tag and (self.scope_depth or matches):
                self.scope_depth += 1
            if not self.scope_depth:
                return
        attrs = dict(attributes)
        fields = {'input': 'value', 'iframe': 'src', 'embed': 'src', 'object': 'data'}
        download = attrs.get('download')
        if tag == 'a' and attrs.get('href') and (attrs.get('type') == 'application/pdf'
                or isinstance(download, str) and download.lower().endswith('.pdf')):
            self.resources.append((attrs['href'], 'Baixar PDF publicado'))
        if tag in fields and attrs.get(fields[tag]):
            self.resources.append((attrs[fields[tag]], attrs.get('title', attrs.get('aria-label', 'Arquivo publicado'))))
        for key in ('data-url', 'data-href', 'data-pdf'):
            if attrs.get(key):
                self.resources.append((attrs[key], attrs.get('title', 'Arquivo publicado')))

    def handle_endtag(self, tag):
        if tag == self.scope_tag and self.scope_depth:
            self.scope_depth -= 1


def publication_resources(url, body, excluded_terms=(), scope_tag=None, scope_class=None):
    """Return observed PDF or download links, excluding manuals and other configured non-publications."""
    if not isinstance(url, str) or not isinstance(body, bytes) or not isinstance(excluded_terms, (list, tuple)):
        raise ValueError('Invalid publication listing')
    if scope_tag not in (None, 'main', 'article', 'section', 'div'):
        raise ValueError('Invalid publication listing scope')
    if scope_class is not None and (not isinstance(scope_class, str) or not scope_class or len(scope_class) > 4000):
        raise ValueError('Invalid publication listing class')
    from .banks import normalized
    text = body.decode('utf-8', errors='replace')
    anchors, fields = Links(scope_tag=scope_tag, scope_class=scope_class), ResourceFields(scope_tag=scope_tag, scope_class=scope_class)
    anchors.feed(text)
    fields.feed(text)
    found = {}
    for href, label in [*((href, label) for href, label, _ in anchors.links), *fields.resources]:
        if not href.strip() or href.strip().startswith('#'):
            continue
        try:
            link = urljoin(url, href).split('#')[0]
            if not public_url(link):
                continue
            link = embedded_pdf_url(link)
        except ValueError:
            continue
        context = normalized(unquote(link) + ' ' + label)
        if excluded_publication(context, excluded_terms):
            continue
        # A PDF extension may be in a query value rather than the URL path.
        pdf = re.search(r'\.pdf(?:$|[?&#])', unquote(link), re.I) is not None
        download = any(term in normalized(label) for term in ('baixar', 'download')) and any(term in normalized(label) for term in ('edicao', 'diario', 'pdf'))
        if pdf or download:
            found[link] = label
    return [{'url': link, 'label': label} for link, label in found.items()]
