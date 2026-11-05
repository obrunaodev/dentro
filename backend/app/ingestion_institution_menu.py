"""Acquire namespace-bound institutional menu recipes from literal observed purpose branches."""
import hashlib
from urllib.parse import parse_qs, urlsplit

from collectors.institution_menus import PURPOSE, anchor_text, menu_nodes, own_anchor, parse_menu_listing
from collectors.listing_records import ListingTree
from collectors.registry import validate_source
from collectors.sources import archive_response
from .ingestion_institution_listing import InstitutionNamespaceViolation, _origin, _transport


def acquire_institution_menu(entry, body, policy, result):
    """Verify finite menu structure while leaving institution-wide exhaustion unconfirmed."""
    if (not isinstance(entry, dict) or entry.get('kind') != 'institution' or not isinstance(body, bytes)
            or not isinstance(policy, dict) or not isinstance(result, dict)):
        raise ValueError('Invalid institution menu acquisition')
    try:
        observed = _origin(body, entry['url'], entry['url'])
        definition = _definition(entry, body, observed)
        rows, metadata = parse_menu_listing(body, definition, observed)
        if not any(row['record_type'] == 'contest_candidate' for row in rows):
            raise ValueError('institution_menu_has_no_candidate_leaves')
        digest = hashlib.sha256(body).hexdigest()
        receipt = {'url': observed, 'requested_url': entry['url'], **_transport(body), 'sha256': digest,
            'archive_key': archive_response('validation_pages', body, digest), 'raw_rows': metadata['raw_rows'],
            'exhaustion': metadata['exhaustion'], 'next_url': None, 'menu_receipt': metadata['menu_receipt'],
            'records': [{key: row[key] for key in ('record_key', 'title', 'url', 'published_at', 'original_published_at', 'field_evidence')} for row in rows]}
    except InstitutionNamespaceViolation:
        raise
    except (ValueError, UnicodeError) as error:
        result['menu_acquisition'] = {'state': 'unsupported', 'reason': str(error)}
        return False
    entry['proposed_definition'] = definition
    entry['reader_template'] = definition
    result.update(status='sample_validated', reason='institution_menu_structure_verified', enumeration_verified=True,
        document_extraction_verified=False, listing_url=observed,
        listing_receipt={'pages': [receipt], 'complete': False, 'scope': 'observed_menu_branches', 'next_url': None},
        menu_acquisition={'state': 'verified', 'policy': 1},
        listing_acquisition={'state': 'verified', 'protocol': 'institution_menu', 'policy': 1})
    return True


def _definition(entry, body, observed):
    tree = ListingTree()
    from collectors.html_encoding import strict_html
    tree.feed(strict_html(body))
    nodes = list(menu_nodes(tree.root))
    candidates = []
    for root, ancestors in nodes:
        if root.tag not in ('ul', 'ol') or not root.attrs.get('id') or any(parent.tag in ('ul', 'ol') for parent in ancestors):
            continue
        if not any(parent.tag == 'nav' or parent.attrs.get('role') == 'navigation' for parent in ancestors):
            continue
        branches = _purpose_branches(root)
        if branches:
            candidates.append((root, branches))
    if len(candidates) != 1:
        raise ValueError('institution_menu_root_unconfirmed')
    root, branches = candidates[0]
    namespace = parse_qs(urlsplit(entry['url']).query, keep_blank_values=True)
    if any(len(values) != 1 or not values[0] for values in namespace.values()):
        raise ValueError('institution_menu_query_namespace_ambiguous')
    config = {'record_reader': {'mode': 'institution_menu', 'root': {'tag': root.tag, 'id': root.attrs['id']},
        'branches': branches, 'id_attribute': 'id', 'membership_policy': 1}}
    if namespace:
        config['namespace_query'] = {key: values[0] for key, values in namespace.items()}
    return validate_source({'url': observed, 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(observed).hostname], 'path_prefix': urlsplit(entry['url']).path or '/', 'config': config})


def _purpose_branches(root):
    branches, chosen = [], []
    for node, ancestors in menu_nodes(root):
        if node.tag != 'li' or not node.attrs.get('id'):
            continue
        label = anchor_text(own_anchor(node))
        from collectors.banks import normalized
        if PURPOSE.fullmatch(normalized(label)) is None:
            continue
        if any(parent is branch for parent in ancestors for branch in chosen):
            raise ValueError('institution_menu_purpose_branches_overlap')
        branches.append({'selector': {'tag': 'li', 'id': node.attrs['id']}, 'purpose_text': label})
        chosen.append(node)
    if len(branches) > 10:
        raise ValueError('institution_menu_branch_budget_exceeded')
    return branches
