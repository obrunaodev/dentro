"""Verify one edital across a gazette act and an independently evidenced portal listing."""
import re
from urllib.parse import urljoin

from collectors.banks import normalized
from collectors.listing_records import _text
from collectors.protocols import parse_html
from .ingestion_html import scoped_html_projection
from .ingestion_institution_listing import LISTING_LABELS, _navigation_nodes, _tree
from .ingestion_issuer_alias import same_act_issuer_alias
from .ingestion_employers import issuer_name_key
from .notice_details import canonical_notice_id


def verify_portal_edition(legal_name, notice_id, article_text, root_url, root, definition, listing, detail):
    """Match an exact notice and issuer across bounded archived public pages."""
    if any(not isinstance(value, str) or not value.strip() for value in (legal_name, notice_id, article_text, root_url)):
        raise ValueError('Invalid edition portal evidence')
    if not isinstance(definition, dict) or any(not isinstance(body, bytes) for body in (root, listing, detail)):
        raise ValueError('Invalid edition portal pages')
    expected = canonical_notice_id(notice_id)
    if expected is None or root_url == definition.get('url'):
        return None
    if not _links_listing(root, root_url, definition['url']):
        return None
    rows, _ = parse_html(listing, definition, definition['url'])
    matches = [row for row in rows if _card_notice(row['title']) == expected]
    if len(matches) != 1 or not isinstance(matches[0].get('institution'), str):
        return None
    row = matches[0]
    alias = ({'legal_name': legal_name, 'displayed_name': row['institution'], 'method': 'exact'}
             if issuer_name_key(legal_name) == issuer_name_key(row['institution'])
             else same_act_issuer_alias(article_text, legal_name, row['institution']))
    if alias is None:
        return None
    projection = scoped_html_projection(detail, row['url'], definition['config'].get('document', {}))
    if projection is None or not _detail_matches(projection['text'], expected, row['institution']):
        return None
    return {'notice_id': expected, 'issuer_alias': alias, 'record_key': row['record_key'],
            'listing_url': definition['url'], 'detail_url': row['url'], 'title': row['title']}


def _links_listing(body, root_url, listing_url):
    tree = _tree(body)
    urls = {urljoin(root_url, node.attrs['href']) for node in _navigation_nodes(tree.root)
            if node.tag == 'a' and node.attrs.get('href') and normalized(_text(node)) in LISTING_LABELS}
    return urls == {listing_url}


def _card_notice(title):
    if not isinstance(title, str):
        return None
    match = re.fullmatch(r'\s*concurso\s+publico\s*[-–—]\s*(\d+)\s*/\s*((?:19|20)\d{2})\s*', normalized(title))
    return canonical_notice_id('/'.join(match.groups())) if match else None


def _detail_matches(text, notice, issuer):
    folded, issuer = normalized(text), normalized(issuer)
    if issuer not in folded[:3000]:
        return False
    numbers = {canonical_notice_id('/'.join(match)) for match in re.findall(
        r'\bedital\s+de\s+abertura\s+(\d+)\s*[-/]\s*((?:19|20)\d{2})\b', folded)}
    return numbers == {notice}
