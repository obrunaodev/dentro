"""Prove detached annex ownership from original PDF links and bounded selected acts."""
import copy
import re

from collectors.banks import normalized
from .notice_details import canonical_notice_id
from .ingestion_storage import identity


def _notice(label):
    found = {canonical_notice_id(value) for value in re.findall(r'\b\d+\s*/\s*(?:19|20)\d{2}\b', label)}
    return next(iter(found)) if len(found) == 1 else None


def _label(value):
    return normalized(' '.join(re.sub(r'^(?:Ver\s+)?Anexo:\s*', '', value.strip(), flags=re.I).split()))


def _reference_links(parent, annex, digest):
    found = []
    for ref in parent.get('annex_references', []):
        if (ref.get('page_occurrences') != 1 or ref['start']['page'] != ref['end']['page'] or _label(ref['text']) != _label(annex['annex_label'])
                or not (parent['start']['page'], parent['start']['line']) <= (ref['start']['page'], ref['start']['line'])
                or not (ref['end']['page'], ref['end']['line']) <= (parent['end']['page'], parent['end']['line'])):
            continue
        links = parent.get('pdf_links', {}).get(str(ref['start']['page']), [])
        if any(link.get('state') in ('invalid_annotation','invalid_rectangle','unsupported_geometry','metadata_unavailable') for link in links):
            continue
        groups = {}
        for link in links:
            if link.get('state') != 'internal' or link.get('document_sha256') != digest:
                continue
            key = (link['target_page'], tuple(link['destination']))
            groups.setdefault(key, []).append(link)
        label_groups = []
        for (target, _), group in groups.items():
            ordered = sorted(group, key=lambda item: (-item['rect'][3], item['rect'][0]))
            if any(item.get('source_occurrences') != 1 for item in ordered):
                continue
            if len(ordered) > 4 or len({tuple(item['rect']) for item in ordered}) != len(ordered):
                continue
            # Split labels must be one short contiguous reference, not separate links elsewhere on the page.
            if any(abs(a['rect'][1]-b['rect'][3]) > 20 for a, b in zip(ordered, ordered[1:])):
                continue
            if any(link.get('state') != 'internal' and 'rect' in link and any(
                    link['rect'][0] < item['rect'][2] and link['rect'][2] > item['rect'][0]
                    and link['rect'][1] < item['rect'][3] and link['rect'][3] > item['rect'][1] for item in ordered) for link in links):
                continue
            literal = ' '.join(item['literal'] for item in ordered)
            if _label(literal) == _label(ref['text']):
                label_groups.append((target,ordered))
        if len(label_groups) == 1:
            target, ordered = label_groups[0]
            if (target == annex['start']['page']
                    and all(_label(item['target_literal']) == _label(annex['annex_label']) for item in ordered)):
                found.append({'reference': ref, 'links': ordered})
    return found


def relate_annex(annex, parents, digest):
    """Return a separate unit only after a unique digest-bound reference proves its parent."""
    if not isinstance(annex, dict) or not isinstance(parents, list) or len(parents) > 128 or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('Invalid annex relationship input')
    result = copy.deepcopy(annex)
    result.update(boundary_confirmed=False, reason='annex_relationship_unproven')
    if not result.get('is_annex') or not result.get('annex_boundary_confirmed'):
        return result
    notice = _notice(result['annex_label'])
    matches = []
    for parent in parents:
        if (not parent.get('boundary_confirmed') or parent.get('is_annex') or parent.get('annex_reference_overflow')
                or canonical_notice_id(parent.get('native_id')) != notice or not notice or not parent.get('issuer')
                or result.get('issuer') is not None and normalized(result['issuer']) != normalized(parent['issuer'])):
            continue
        for proof in _reference_links(parent, result, digest):
            matches.append((parent, proof))
    if len(matches) != 1:
        result['reason'] = 'ambiguous_annex_relationship' if matches else 'annex_relationship_unproven'
        return result
    parent, proof = matches[0]
    proof.update(document_sha256=digest, parent_unit_key=parent['unit_key'], parent_start=parent['start'], parent_end=parent['end'],
                 parent_issuer=parent['issuer'], notice_id=notice, target_start=result['start'], target_end=result['end'])
    result.update(native_id=notice, issuer=parent['issuer'], boundary_confirmed=True, reason='pdf_internal_annex',
                  unit_key='annex:'+identity({'digest':digest, 'start':result['start']}), annex_relationship=proof)
    return result
