"""Read replay-bound official sections without treating interface groups as concurso identities."""
import hashlib
import json
import re
from collections import Counter
from urllib.parse import urljoin

from .banks import normalized, public_url
from .html_encoding import decoding_identity, encoding_evidence, strict_html
from .listing_records import Element, ListingTree, _hidden, _matches, _text, validate_record_reader

MODE = 'institution_sections'
IGNORED = {'nav', 'footer', 'aside', 'script', 'style', 'template', 'noscript'}


def validate_sections_reader(config):
    """Accept only declarative scopes and explicit control-to-panel relationships."""
    required = {'mode', 'root', 'purpose', 'group', 'header', 'control', 'label', 'panel', 'standalone'}
    if not isinstance(config, dict) or set(config) != required or config['mode'] != MODE:
        raise ValueError('Invalid institutional sections reader')
    for name in required - {'mode'}:
        if not isinstance(config[name], dict):
            raise ValueError('Institution sections selectors must be objects')
        validate_record_reader({'record': config[name], 'link': {'tag': 'a'}})
    if config['purpose'].get('tag') not in ('h1', 'h2') or config['standalone'].get('tag') not in ('h2', 'h3'):
        raise ValueError('Institution sections require explicit purpose headings')


def section_nodes(root, path=(), ancestors=()):
    """Traverse only observed content nodes and retain exact archived element locations."""
    pending, count = [(root, path, ancestors)], 0
    while pending:
        node, locator, trail = pending.pop()
        if not isinstance(node, Element) or node.tag in IGNORED or _hidden(node):
            continue
        count += 1
        if count > 10000 or len(trail) > 48:
            raise ValueError('Institution section structure exceeds its bounded scope')
        yield node, locator, trail
        pending.extend((child, (*locator, index), (*trail, node))
                       for index, child in reversed(list(enumerate(node.children))) if isinstance(child, Element))


def parse_sections_listing(body, source, url):
    """Emit discovery groups with unknown legal identity and no completeness or ownership claim."""
    if (not isinstance(body, bytes) or not 1 <= len(body) <= 5 * 1024 * 1024 or not public_url(url)
            or not isinstance(source, dict) or not isinstance(source.get('id'), str) or not source['id'].strip()
            or len(source['id']) > 240 or not isinstance(source.get('config'), dict)):
        raise ValueError('Invalid institutional sections input')
    config = source['config'].get('record_reader')
    validate_sections_reader(config)
    tree = ListingTree()
    tree.feed(strict_html(body))
    scopes = [(node, path) for node, path, _ in section_nodes(tree.root) if _matches(node, config['root'])]
    if len(scopes) != 1:
        raise ValueError('institution_sections_root_ambiguous')
    root, root_path = scopes[0]
    nodes = list(section_nodes(root, root_path))
    purposes = [node for node, _, _ in nodes if _matches(node, config['purpose'])]
    if len(purposes) != 1 or not re.fullmatch(r'concursos?(?: publicos?)?', normalized(_text(purposes[0]))):
        raise ValueError('institution_sections_purpose_unconfirmed')
    candidates = _section_candidates(nodes, config)
    if not 1 <= len(candidates) <= 32:
        raise ValueError('institution_sections_count_unconfirmed')
    ids = _document_ids(tree.root)
    proofs = [_section_proof(node, path, ancestors, kind, config, url, ids)
              for node, path, ancestors, kind in candidates]
    from .institution_section_semantics import section_semantic_digest
    for (node, _, _, kind), proof in zip(candidates, proofs):
        if proof.get('reason') is not None:
            continue
        binding = None
        if kind == 'controlled_panel':
            header = next(child for child in node.children if isinstance(child, Element) and _matches(child, config['header']))
            panel = next(child for child in node.children if isinstance(child, Element) and _matches(child, config['panel']))
            control = next(child for child, _, _ in section_nodes(header) if _matches(child, config['control']))
            binding = {'header': header, 'control': control, 'panel': panel}
        proof['semantic_digest'] = section_semantic_digest(node, proof['semantic_path'], document_root=tree.root, binding=binding)
    collisions = Counter(tuple(normalized(value) for value in proof['semantic_path']) for proof in proofs)
    for proof in proofs:
        if collisions[tuple(normalized(value) for value in proof['semantic_path'])] > 1:
            if proof.get('reason') is None:
                proof['reason'] = 'duplicate_section_path'
    if len(json.dumps(proofs, ensure_ascii=False).encode()) > 512 * 1024:
        raise ValueError('Institution sections exceed their evidence budget')
    records = [{**_record(source['id'], url, proof), 'html_decoding': decoding_identity(body)}
               for proof in proofs if proof.get('reason') is None]
    return records, {'count': len(proofs), 'raw_rows': len(proofs), 'unresolved_rows': len(proofs) - len(records),
        'next_url': None, 'exhaustion': 'unknown', 'section_map': {record['record_key']: {
            'semantic_digest': record['record_locator']['semantic_digest'], 'html_decoding': record['html_decoding']} for record in records},
        'section_receipt': {'policy': 1, 'sha256': hashlib.sha256(body).hexdigest(),
        'encoding_evidence': encoding_evidence(body), 'observed_sections': len(proofs), 'groups': proofs,
        'expected_edition_count': None, 'institution_listing_complete': False}}


def _document_ids(root):
    # HTML control targets use document-global IDs even when their content is
    # read from a narrower declared scope; ignored chrome can still collide.
    pending, ids = [root], Counter()
    while pending:
        node = pending.pop()
        if node.attrs.get('id'):
            ids[node.attrs['id']] += 1
        pending.extend(child for child in node.children if isinstance(child, Element))
    return ids


def _section_candidates(nodes, config):
    candidates = [(node, path, trail, 'controlled_panel') for node, path, trail in nodes if _matches(node, config['group'])]
    for node, path, trail in nodes:
        if (_matches(node, config['standalone']) and re.search(r'\bconcursos?\b.*\bautorizad[oa]s?\b', normalized(_text(node)))
                and trail and not any(_matches(parent, config['group']) for parent in trail)):
            parent = trail[-1]
            parent_path = path[:-1]
            candidates.append((parent, parent_path, trail[:-1], 'authorization_section'))
    return candidates


def _section_proof(node, path, ancestors, kind, config, url, ids):
    semantic = _heading_path((*ancestors, node))
    proof = {'kind': kind, 'locator': list(path), 'semantic_path': semantic, 'title': None,
             'notice_id': None, 'institution': None, 'published_at': None, 'lifecycle': None,
             'document_ownership': 'unconfirmed'}
    if kind == 'controlled_panel':
        if any(_matches(parent, config['group']) for parent in ancestors):
            return {**proof, 'reason': 'nested_controlled_section_unsupported'}
        selected = _controlled_panel(node, config, ids)
        if selected.get('reason'):
            return {**proof, **selected}
        proof.update({key: value for key, value in selected.items() if key != 'node'})
        proof['semantic_path'] = [*semantic, proof['title']]
        content = selected['node']
    else:
        headings = [child for child in node.children if isinstance(child, Element) and _matches(child, config['standalone'])]
        section_nodes_seen = list(section_nodes(node))
        if (not ancestors or len(headings) != 1
                or any(_matches(child, config['group']) or re.fullmatch(r'h[1-6]', child.tag)
                       and child is not headings[0] for child, _, _ in section_nodes_seen)):
            return {**proof, 'reason': 'standalone_section_scope_unconfirmed'}
        proof['title'] = _text(headings[0])
        proof['semantic_path'] = [*semantic, proof['title']]
        content = node
    if not proof['semantic_path'] or any(not value or len(value) > 2000 for value in proof['semantic_path']):
        return {**proof, 'reason': 'section_heading_path_unconfirmed'}
    links = _section_links(content, url)
    proof.update(links=links, excerpt=_text(content)[:6000], text_truncated=len(_text(content)) > 6000)
    return proof


def _controlled_panel(group, config, ids):
    headers = [node for node in group.children if isinstance(node, Element) and _matches(node, config['header'])]
    panels = [node for node in group.children if isinstance(node, Element) and _matches(node, config['panel'])]
    if len(headers) != 1 or len(panels) != 1:
        return {'reason': 'section_control_structure_unconfirmed'}
    header, panel = headers[0], panels[0]
    controls = [node for node, _, _ in section_nodes(header) if _matches(node, config['control'])]
    if len(controls) != 1:
        return {'reason': 'section_control_ambiguous'}
    control = controls[0]
    labels = [node for node, _, _ in section_nodes(control) if _matches(node, config['label'])]
    panel_id, header_id = panel.attrs.get('id'), header.attrs.get('id')
    if (not panel_id or not header_id or ids[panel_id] != 1 or ids[header_id] != 1 or control.attrs.get('aria-controls') != panel_id
            or control.attrs.get('data-target') != '#' + panel_id or panel.attrs.get('aria-labelledby') != header_id
            or len(labels) != 1):
        return {'reason': 'section_control_target_unconfirmed'}
    descendants = list(section_nodes(panel))
    if any(_matches(node, config['group']) or _matches(node, config['control'])
           and ('aria-controls' in node.attrs or 'data-target' in node.attrs) for node, _, _ in descendants):
        return {'reason': 'nested_controlled_section_unsupported'}
    title = _text(labels[0])
    if not title or len(title) > 2000:
        return {'reason': 'section_label_unconfirmed'}
    return {'node': panel, 'title': title, 'observed_unresolved_controls': sum(
        node.tag == 'button' for node, _, _ in descendants), 'control_evidence': {'header_id': header_id, 'panel_id': panel_id}}


def _heading_path(trail):
    headings = []
    for index, parent in enumerate(trail[:-1]):
        child = trail[index + 1]
        for sibling in parent.children:
            if sibling is child:
                break
            if isinstance(sibling, Element) and re.fullmatch(r'h[1-6]', sibling.tag) and not _hidden(sibling):
                level, label = int(sibling.tag[1]), _text(sibling)
                headings = [(rank, text) for rank, text in headings if rank < level] + [(level, label)]
    return [value for _, value in headings]


def _section_links(content, url):
    links = []
    for node, locator, _ in section_nodes(content):
        if node.tag != 'a' or 'href' not in node.attrs:
            continue
        literal = node.attrs['href']
        if not isinstance(literal, str) or not literal or len(literal) > 16384:
            raise ValueError('Institution section anchor exceeds its bounded size')
        target = urljoin(url, literal)
        links.append({'url': target, 'literal': literal, 'title': _text(node), 'locator': list(locator),
                      'relationship': 'unconfirmed' if public_url(target) else 'rejected_non_public_url'})
        if len(links) > 512:
            raise ValueError('Institution section exceeds its literal-link budget')
    return links


def _record(source, url, proof):
    key = hashlib.sha256(json.dumps({'root': url, 'path': [normalized(value) for value in proof['semantic_path']]},
                                   sort_keys=True).encode()).hexdigest()
    return {'record_key': 'section:' + key, 'record_type': 'contest_candidate', 'title': proof['title'], 'url': url,
            'institution': None, 'published_at': None, 'excerpt': proof['excerpt'],
            'contest_metadata': {'notice_id': None, 'lifecycle': None}, 'observed_links': proof['links'],
            'record_locator': {'kind': 'html_section', 'locator': proof['locator'], 'semantic_path': proof['semantic_path'], 'semantic_digest': proof['semantic_digest']}}
