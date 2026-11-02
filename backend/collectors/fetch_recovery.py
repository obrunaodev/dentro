"""Resolve observed official replacement links without searches, guessed routes or model calls."""
import re
from datetime import datetime
from urllib.parse import unquote, urljoin, urlsplit

from .association import expected_notices, notice_references
from .banks import normalized, public_url
from .document_html import DocumentHTML
from .publication_links import publication_resources, ResourceFields
from .catalog_scope import CATALOG_YEARS, BRAZIL, on_demand_document


class DocumentContentError(ValueError):
    """Retain a bounded response for deterministic inspection at the fetch boundary."""
    def __init__(self, message, body):
        if not isinstance(message, str) or not isinstance(body, bytes):
            raise ValueError('Invalid document content failure')
        super().__init__(message)
        self.body = body


class UnsupportedDocumentFormat(ValueError):
    """Keep unsupported binary evidence out of the HTML reader."""


def fetch_exclusion(url, context, source=None):
    """Reject clearly dated legacy assets and non-publication utility pages before fetching."""
    if not isinstance(url, str) or not isinstance(context, dict):
        raise ValueError('Invalid fetch scope')
    if source == 'history' or context.get('source_definition', {}).get('role') == 'history':
        return None
    path = normalized(unquote(urlsplit(url).path))
    if re.search(r'/(?:faq|perguntas-frequentes|politica-de-privacidade)(?:/|$)', path):
        return 'not_a_concurso_publication'
    # Apply only to an explicitly named legacy file, not a recent act citing an old edital.
    name = path.rsplit('/', 1)[-1]
    years = re.findall(r'(?:concurso|edital|prova|gabarito)[^\d/]{0,30}((?:19|20)\d{2})(?!\d)', name)
    if years and all(int(year) < datetime.now(BRAZIL).year - CATALOG_YEARS for year in years):
        return 'legacy_asset_before_catalog_window'
    return None


def replacement_links(source, failed, page, body, context):
    """Require official authority plus a matching identity, filename or unambiguous viewer embed."""
    from .documents import permitted_url, eligible_followup
    if not all(isinstance(value, str) for value in (source, failed, page)) or not isinstance(body, bytes) or not isinstance(context, dict):
        raise ValueError('Invalid replacement evidence')
    if not permitted_url(source, page, context=context):
        return []
    parser = DocumentHTML()
    parser.feed(body.decode('utf-8', errors='replace'))
    fields = ResourceFields()
    fields.feed(body.decode('utf-8', errors='replace'))
    embedded = {urljoin(page, href).split('#')[0] for href, _ in fields.resources}
    links = [(urljoin(page, href).split('#')[0], parser.link_contexts.get(index, label))
             for index, (href, label) in enumerate(parser.labeled_links) if index not in parser.navigation_links]
    links.extend((item['url'], item['label']) for item in publication_resources(page, body))
    expected = set(expected_notices(context))
    focused = (set(notice_references(' '.join(parser.headings))) == expected and bool(expected)
               or page == context.get('url') and page != context.get('source_definition', {}).get('url'))
    original_name = unquote(urlsplit(failed).path).rsplit('/', 1)[-1].casefold()
    found = {}
    for url, label in links:
        if url == failed or not public_url(url) or not permitted_url(source, url, context=context):
            continue
        viewer = page == failed and url in embedded and urlsplit(url).path.lower().endswith('.pdf')
        if fetch_exclusion(url, context, source) or on_demand_document(source, url, label):
            continue
        if not viewer and not eligible_followup(source, page, url, label, context):
            continue
        observed = set(notice_references(label + ' ' + unquote(url)))
        same_name = (original_name.endswith('.pdf') and (focused or re.fullmatch(r'[a-f0-9]{32,64}\.pdf', original_name))
                     and unquote(urlsplit(url).path).rsplit('/', 1)[-1].casefold() == original_name)
        if observed and expected and not observed <= expected:
            continue
        if same_name or focused and expected and observed == expected or viewer and not observed:
            found[url] = {'url': url, 'label': label, 'discovered_from': page,
                          'basis': 'filename' if same_name else 'notice_identity' if observed else 'viewer_embed'}
    # Multiple plausible replacements require better evidence, never a guessed choice.
    return list(found.values()) if len(found) == 1 else []


def recovered_html_scope(body, context):
    """Allow a changed semantic HTML container only when its heading proves the expected edital."""
    if not isinstance(body, bytes) or not isinstance(context, dict):
        raise ValueError('Invalid HTML recovery evidence')
    expected = set(expected_notices(context))
    if not expected:
        return None
    for tag in ('main', 'article'):
        parser = DocumentHTML(scoped_tag=tag)
        parser.feed(body.decode('utf-8', errors='replace'))
        if parser.scope_found and set(notice_references(' '.join(parser.headings))) == expected:
            return tag
    return None
