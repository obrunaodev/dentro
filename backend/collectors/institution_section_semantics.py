"""Fingerprint complete section content without volatile verified control identifiers."""
import hashlib
import json

from .listing_records import Element


def section_semantic_digest(group, semantic_path, *, document_root, binding=None):
    """Hash a bounded complete group, normalizing only proved reciprocal control references."""
    if (not isinstance(group, Element) or not isinstance(document_root, Element)
            or not isinstance(semantic_path, list) or not 1 <= len(semantic_path) <= 48
            or any(not isinstance(value, str) or not value.strip() or len(value) > 2000 for value in semantic_path)):
        raise ValueError('Invalid section semantic input')
    document = _nodes(document_root, 30000, 128)
    nodes = _nodes(group, 10000, 48)
    if not any(node is group for node in document):
        raise ValueError('Section is outside its retained document')
    replacements = _binding_replacements(binding, nodes, document)
    canonical = _canonical(group, replacements)
    payload = json.dumps({'path': semantic_path, 'content': canonical}, sort_keys=True,
                         ensure_ascii=False, separators=(',', ':')).encode()
    if len(payload) > 512 * 1024:
        raise ValueError('Section semantic content exceeds its bounded size')
    return hashlib.sha256(payload).hexdigest()


def _nodes(root, limit, depth_limit):
    pending, result = [(root, 0)], []
    while pending:
        node, depth = pending.pop()
        if not isinstance(node, Element) or depth > depth_limit or len(result) >= limit:
            raise ValueError('Section semantic structure exceeds its bounded size')
        if not isinstance(node.tag, str) or not isinstance(node.attrs, dict) or not isinstance(node.children, list):
            raise ValueError('Invalid section semantic element')
        if any(not isinstance(key, str) or not isinstance(value, str) for key, value in node.attrs.items()):
            raise ValueError('Invalid section semantic attributes')
        result.append(node)
        for child in reversed(node.children):
            if isinstance(child, Element):
                pending.append((child, depth + 1))
            elif not isinstance(child, str):
                raise ValueError('Invalid section semantic content')
    return result


def _binding_replacements(binding, nodes, document):
    if binding is None:
        return {}
    if not isinstance(binding, dict) or set(binding) != {'header', 'control', 'panel'}:
        raise ValueError('Invalid section semantic binding')
    header, control, panel = (binding[key] for key in ('header', 'control', 'panel'))
    if (len({id(header), id(control), id(panel)}) != 3
            or any(not any(node is selected for node in nodes) for selected in (header, control, panel))):
        raise ValueError('Section control binding is outside its group')
    header_id, panel_id = header.attrs.get('id'), panel.attrs.get('id')
    if (not header_id or not panel_id or header_id == panel_id
            or sum(node.attrs.get('id') == header_id for node in document) != 1
            or sum(node.attrs.get('id') == panel_id for node in document) != 1
            or not any(node is control for node in _nodes(header, 10000, 48))
            or control.attrs.get('aria-controls') != panel_id
            or control.attrs.get('data-target') != '#' + panel_id
            or panel.attrs.get('aria-labelledby') != header_id):
        raise ValueError('Section reciprocal control binding is unverified')
    return {id(header): {'id': '$section-header'}, id(panel): {'id': '$section-panel', 'aria-labelledby': '$section-header'},
            id(control): {'aria-controls': '$section-panel', 'data-target': '#$section-panel'}}


def _canonical(node, replacements):
    attrs = {**node.attrs, **replacements.get(id(node), {})}
    return [node.tag, attrs, [_canonical(child, replacements) if isinstance(child, Element) else child
                              for child in node.children]]
