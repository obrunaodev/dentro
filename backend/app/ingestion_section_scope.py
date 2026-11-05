"""Replay one archived interface section without lending it its sibling's content."""
import hashlib
import re

from collectors.html_encoding import ArchivedHtmlBody, decoding_identity, encoding_evidence, strict_html
from collectors.institution_sections import IGNORED, parse_sections_listing, section_nodes
from collectors.listing_records import Element, ListingTree, _hidden, _matches
from .ingestion_html import HTML_POLICY, _content


def section_projection(body, source, url, record, expected=None):
    """Project an exactly replayed original section; current-root permission remains a separate gate."""
    if not isinstance(record, dict) or expected is not None and not isinstance(expected, dict):
        raise ValueError('Invalid archived section proof')
    body = _original_listing_body(body, url, record)
    rows, metadata = parse_sections_listing(body, source, url)
    matches = [row for row in rows if row['record_key'] == record.get('record_key')]
    if len(matches) != 1 or any(record.get(key) != value for key, value in matches[0].items()):
        raise ValueError('Section record does not match its original archived listing')
    actual = matches[0]
    locator = actual['record_locator']['locator']
    proofs = [proof for proof in metadata['section_receipt']['groups'] if proof['locator'] == locator]
    if len(proofs) != 1 or proofs[0].get('reason') is not None:
        raise ValueError('Section locator is absent or ambiguous')
    parser = ListingTree()
    parser.feed(strict_html(body))
    group = _located_element(parser.root, locator)
    content, binding = _content_scope(group, source['config']['record_reader'], proofs[0])
    from collectors.institution_section_semantics import section_semantic_digest
    descriptor = {'kind': 'html_section', 'policy': 1, 'url': url, 'record_key': actual['record_key'],
        'locator': locator, 'semantic_path': proofs[0]['semantic_path'],
        'semantic_digest': section_semantic_digest(group, proofs[0]['semantic_path'],
            document_root=parser.root, binding=binding)}
    if expected is not None and expected != descriptor:
        raise ValueError('Section proof changed from its pinned archived input')
    return _projection(body, url, content, descriptor)


def _original_listing_body(body, url, record):
    if 'listing_evidence' not in record:
        # Pure discovery projection is not proof of persisted archive ownership.
        return body
    receipt = record['listing_evidence']
    if (not isinstance(body, bytes) or not isinstance(receipt, dict) or receipt.get('url') != url
            or receipt.get('sha256') != hashlib.sha256(body).hexdigest()):
        raise ValueError('Section bytes do not match the original archived receipt')
    if 'encoding_evidence' in receipt:
        return ArchivedHtmlBody(body, receipt['encoding_evidence'])
    return body


def _located_element(root, locator):
    if (not isinstance(locator, list) or len(locator) > 48
            or any(type(index) is not int or index < 0 for index in locator)):
        raise ValueError('Invalid archived section locator')
    node = root
    for index in locator:
        if not isinstance(node, Element) or index >= len(node.children):
            raise ValueError('Archived section locator is outside the original document')
        node = node.children[index]
    if not isinstance(node, Element):
        raise ValueError('Archived section locator does not select an element')
    return node


def _content_scope(group, config, proof):
    if proof['kind'] == 'authorization_section':
        return group, None
    if proof['kind'] != 'controlled_panel':
        raise ValueError('Unsupported archived section relationship')
    headers = [node for node in group.children if isinstance(node, Element) and _matches(node, config['header'])]
    panels = [node for node in group.children if isinstance(node, Element) and _matches(node, config['panel'])]
    if len(headers) != 1 or len(panels) != 1:
        raise ValueError('Archived section no longer has its unique header and panel')
    if _hidden(panels[0]):
        raise ValueError('Archived section panel is hidden')
    controls = [node for node, _, _ in section_nodes(headers[0]) if _matches(node, config['control'])]
    if len(controls) != 1:
        raise ValueError('Archived section no longer has its unique control')
    return panels[0], {'header': headers[0], 'control': controls[0], 'panel': panels[0]}


def _projection(body, url, content, descriptor):
    tree = _project_section(content)
    if tree is None:
        raise ValueError('Archived section content is hidden or unsupported')
    parts, links = [], []
    _content(tree, url, parts, links)
    text = '\n'.join(line.strip() for line in ''.join(parts).splitlines() if line.strip())
    if not text or len(text) > 100000 or len(links) > 512:
        raise ValueError('Archived section content is empty or exceeds its inspection budget')
    return {'kind': 'declared_html_section', 'policy_version': HTML_POLICY,
        'html_decoding': decoding_identity(body), 'encoding_evidence': encoding_evidence(body),
        'sha256': hashlib.sha256(body).hexdigest(), 'section': descriptor,
        'tree': tree, 'text': text, 'links': links}


def _project_section(node, preserve=False):
    if isinstance(node, str):
        return node if preserve else re.sub(r'\s+', ' ', node)
    if node.tag in IGNORED or _hidden(node):
        return None
    children = [_project_section(child, preserve or node.tag == 'pre') for child in node.children]
    return {'tag': node.tag, 'attributes': dict(node.attrs),
            'children': [child for child in children if child is not None and child != '']}
