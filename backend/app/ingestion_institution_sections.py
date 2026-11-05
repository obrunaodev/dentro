"""Acquire section readers from observed reciprocal controls without granting publisher authority."""
import hashlib
import json
import re
from itertools import product
from math import prod
from urllib.parse import parse_qs, urlsplit

from collectors.banks import normalized
from collectors.html_encoding import encoding_evidence, strict_html
from collectors.institution_sections import MODE, parse_sections_listing, section_nodes
from collectors.listing_records import Element, ListingTree, _text
from collectors.registry import validate_source
from collectors.sources import archive_response
from .ingestion_institution_listing import InstitutionNamespaceViolation, _origin, _transport


def acquire_institution_sections(entry, body, policy, result):
    """Propose only a completely replayed observed section recipe; legal identities remain unknown."""
    if (not isinstance(entry, dict) or entry.get('kind') != 'institution' or not isinstance(body, bytes)
            or not 1 <= len(body) <= 5 * 1024 * 1024
            or not isinstance(policy, dict) or not isinstance(result, dict)
            or any(key not in entry for key in ('id', 'url', 'label', 'jurisdiction', 'branch', 'geography'))
            or not isinstance(entry.get('id'), str) or not entry['id']
            or not isinstance(entry.get('url'), str) or not entry['url']):
        raise ValueError('Invalid institutional sections acquisition')
    try:
        observed = _origin(body, entry['url'], entry['url'])
        definition, rows, metadata = _definition(entry, body, observed)
        digest = hashlib.sha256(body).hexdigest()
        receipt = {'url': observed, 'requested_url': entry['url'], 'sha256': digest,
            'archive_key': archive_response('validation_pages', body, digest), **_transport(body),
            'encoding_evidence': encoding_evidence(body), 'raw_rows': metadata['raw_rows'],
            'exhaustion': 'unknown', 'next_url': None, 'section_receipt': metadata['section_receipt']}
    except InstitutionNamespaceViolation:
        raise
    except (ValueError, UnicodeError) as error:
        result['sections_acquisition'] = {'state': 'unsupported', 'reason': str(error)}
        return False
    entry['proposed_definition'] = definition
    entry['reader_template'] = definition
    result.update(status='sample_validated', reason='institution_sections_structure_verified', enumeration_verified=True,
        document_extraction_verified=False, listing_url=observed,
        listing_receipt={'pages': [receipt], 'complete': False, 'scope': 'observed_interface_sections', 'next_url': None},
        sections_acquisition={'state': 'verified', 'policy': 1, 'observed_sections': len(rows)},
        listing_acquisition={'state': 'verified', 'protocol': MODE, 'policy': 1})
    return True


def _definition(entry, body, observed):
    tree = ListingTree()
    tree.feed(strict_html(body))
    nodes = list(section_nodes(tree.root))
    purposes = [(node, trail) for node, _, trail in nodes if node.tag in ('h1', 'h2')
                and re.fullmatch(r'concursos?(?: publicos?)?', normalized(_text(node)))]
    if len(purposes) != 1:
        raise ValueError('institution_sections_purpose_unconfirmed')
    purpose, trail = purposes[0]
    for root in reversed(trail):
        if root.tag not in ('main', 'article', 'section', 'div'):
            continue
        candidates = _scope_candidates(entry, body, observed, root, purpose)
        if candidates:
            signatures = {json.dumps([row['record_key'] for row in rows]): (definition, rows, metadata)
                          for definition, rows, metadata in candidates}
            if len(signatures) != 1:
                raise ValueError('institution_sections_recipe_ambiguous')
            return next(iter(signatures.values()))
    raise ValueError('institution_sections_observed_structure_unconfirmed')


def _scope_candidates(entry, body, observed, root, purpose):
    pairs = _observed_pairs(root)
    if not 1 <= len(pairs) <= 32:
        return []
    group_options = _selectors([pair[0] for pair in pairs])
    header_options = _selectors([pair[1] for pair in pairs])
    panel_options = _selectors([pair[3] for pair in pairs])
    labels = [node for node in pairs[0][2].children if isinstance(node, Element) and _text(node)]
    label_options = [selector for node in labels for selector in _selectors([node])]
    group_ids = {id(pair[0]) for pair in pairs}
    authorizations = [node for node, _, trail in section_nodes(root) if node.tag in ('h2', 'h3')
                      and not any(id(parent) in group_ids for parent in trail)
                      and re.search(r'\bconcursos?\b.*\bautorizad[oa]s?\b', normalized(_text(node)))]
    standalone = {'tag': authorizations[0].tag if authorizations else 'h2'}
    candidates = []
    options = (_selectors([root]), group_options, header_options, panel_options, label_options)
    if prod(len(values) for values in options) > 128:
        return []
    for scope, group, header, panel, label in product(*options):
        reader = {'mode': MODE, 'root': scope, 'purpose': {'tag': purpose.tag}, 'group': group,
            'header': header, 'control': {'tag': pairs[0][2].tag}, 'label': label,
            'panel': panel, 'standalone': standalone}
        candidate = _try_recipe(entry, body, observed, reader, len(pairs) + len(authorizations))
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def _observed_pairs(root):
    pairs = []
    for control, _, trail in section_nodes(root):
        target = control.attrs.get('aria-controls')
        if control.tag not in ('button', 'a') or not target or control.attrs.get('data-target') != '#' + target or len(trail) < 2:
            continue
        header, group = trail[-1], trail[-2]
        panels = [node for node in group.children if isinstance(node, Element) and node.attrs.get('id') == target]
        if len(panels) == 1 and panels[0].attrs.get('aria-labelledby') == header.attrs.get('id'):
            pairs.append((group, header, control, panels[0]))
    return pairs


def _selectors(nodes):
    if not nodes or len({node.tag for node in nodes}) != 1:
        return []
    classes = set(nodes[0].attrs.get('class', '').split())
    for node in nodes[1:]:
        classes &= set(node.attrs.get('class', '').split())
    return [{'tag': nodes[0].tag, 'class': value} for value in sorted(classes) if 1 <= len(value) <= 120]


def _try_recipe(entry, body, observed, reader, expected):
    query = parse_qs(urlsplit(entry['url']).query, keep_blank_values=True)
    if any(len(values) != 1 or not values[0] for values in query.values()):
        raise ValueError('institution_sections_query_namespace_ambiguous')
    scope = reader['root']
    config = {'record_reader': reader, 'document': {'html_tag': scope['tag'], 'html_class': scope['class']}}
    if query:
        config['namespace_query'] = {key: values[0] for key, values in query.items()}
    definition = validate_source({'url': observed, 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(observed).hostname], 'path_prefix': urlsplit(entry['url']).path or '/', 'config': config})
    try:
        rows, metadata = parse_sections_listing(body, {**definition, 'id': entry['id']}, observed)
    except ValueError:
        return None
    if metadata['raw_rows'] != expected or metadata['unresolved_rows'] or len(rows) != expected:
        return None
    return definition, rows, metadata
