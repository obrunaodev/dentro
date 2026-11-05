"""Acquire a bounded hierarchy from observed purpose-bound category content."""
import hashlib
from urllib.parse import parse_qs, urlsplit

from collectors.banks import normalized
from collectors.html_encoding import encoding_evidence, strict_html
from collectors.institution_hierarchy import MODE, parse_hierarchy_listing
from collectors.institution_menus import PURPOSE, menu_nodes
from collectors.listing_records import ListingTree, _text
from collectors.registry import validate_source
from collectors.sources import archive_response
from .ingestion_institution_listing import InstitutionNamespaceViolation, _origin, _transport


def acquire_institution_hierarchy(entry, body, policy, result):
    """Qualify observed category navigation without treating the categories as concursos."""
    if (not isinstance(entry, dict) or entry.get('kind') != 'institution' or not isinstance(body, bytes)
            or not isinstance(policy, dict) or not isinstance(result, dict)):
        raise ValueError('Invalid institution hierarchy acquisition')
    try:
        observed = _origin(body, entry['url'], entry['url'])
        definition = _definition(entry, body, observed)
        rows, metadata = parse_hierarchy_listing(body, definition, observed)
        if not rows or metadata['hierarchy_receipt']['shape'] != 'navigation':
            raise ValueError('institution_hierarchy_category_root_unconfirmed')
        digest = hashlib.sha256(body).hexdigest()
        receipt = {'url': observed, 'requested_url': entry['url'], **_transport(body), 'sha256': digest,
            'archive_key': archive_response('validation_pages', body, digest), 'raw_rows': metadata['raw_rows'],
            'exhaustion': 'unknown', 'next_url': None, 'hierarchy_receipt': metadata['hierarchy_receipt'],
            'encoding_evidence': encoding_evidence(body)}
    except InstitutionNamespaceViolation:
        raise
    except (ValueError, UnicodeError) as error:
        result['hierarchy_acquisition'] = {'state': 'unsupported', 'reason': str(error)}
        return False
    entry['proposed_definition'] = definition
    entry['reader_template'] = definition
    result.update(status='sample_validated', reason='institution_hierarchy_structure_verified', enumeration_verified=True,
        document_extraction_verified=False, listing_url=observed,
        listing_receipt={'pages': [receipt], 'complete': False, 'scope': 'observed_hierarchy_root', 'next_url': None},
        hierarchy_acquisition={'state': 'verified', 'policy': 1},
        listing_acquisition={'state': 'verified', 'protocol': MODE, 'policy': 1})
    return True


def _definition(entry, body, observed):
    tree = ListingTree()
    tree.feed(strict_html(body))
    nodes = list(menu_nodes(tree.root))
    purposes = [node for node, _ in nodes if node.attrs.get('aria-current') == 'page'
                and PURPOSE.fullmatch(normalized(_text(node)))]
    if len(purposes) != 1:
        raise ValueError('institution_hierarchy_root_purpose_unconfirmed')
    purpose = purposes[0]
    candidates = []
    for node, trail in nodes:
        if node.tag not in ('div', 'main', 'article', 'section') or not trail or not node.attrs.get('class'):
            continue
        if any(child is purpose for child, _ in menu_nodes(node)):
            continue
        if not any(child is purpose for child, _ in menu_nodes(trail[-1])):
            continue
        for value in node.attrs['class'].split():
            if sum(other.tag == node.tag and value in other.attrs.get('class', '').split() for other, _ in nodes) != 1:
                continue
            reader = {'mode': MODE, 'content': {'tag': node.tag, 'class': value},
                      'purpose': {'tag': 'span', 'where': {'aria-current': 'page'}}}
            definition = _source(entry, observed, reader)
            try:
                rows, metadata = parse_hierarchy_listing(body, definition, observed)
            except ValueError:
                continue
            if rows and metadata['hierarchy_receipt']['shape'] == 'navigation':
                candidates.append(definition)
    if len(candidates) != 1:
        raise ValueError('institution_hierarchy_content_identity_unconfirmed')
    return candidates[0]


def _source(entry, observed, reader):
    query = parse_qs(urlsplit(entry['url']).query, keep_blank_values=True)
    if any(len(values) != 1 or not values[0] for values in query.values()):
        raise ValueError('institution_hierarchy_query_namespace_ambiguous')
    scope = reader['content']
    config = {'record_reader': reader, 'document': {'html_tag': scope['tag'], 'html_class': scope['class']}}
    if query:
        config['namespace_query'] = {key: values[0] for key, values in query.items()}
    return validate_source({'url': observed, 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(observed).hostname], 'path_prefix': urlsplit(entry['url']).path or '/', 'config': config})
