"""Fence menu-derived work against current per-leaf membership and interpretation."""
import json
import re
import time

from collectors.institution_menu_proofs import menu_row_digest
from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identity


def menu_reference(record):
    """Require a replay-bound menu leaf without granting ownership of its entire root."""
    receipt = record.get('listing_evidence', {})
    proof = receipt.get('menu_proof')
    if proof is None:
        if 'menu_row' in record.get('field_evidence', {}):
            raise RouteChanged('Legacy menu record requires current leaf-proof requalification')
        return None
    if (not isinstance(proof, dict) or set(proof) != {'kind', 'policy', 'url', 'record_key', 'semantic_digest'}
            or proof['kind'] != 'menu_leaf' or type(proof['policy']) is not int or proof['policy'] != 1
            or proof['url'] != receipt.get('url') or proof['record_key'] != record.get('record_key')
            or proof['semantic_digest'] != menu_row_digest(record.get('field_evidence', {}).get('menu_row'))
            or record.get('menu_membership') != {'policy': 1, 'semantic_digest': proof['semantic_digest']}
            or not isinstance(record.get('html_decoding'), dict)):
        raise ValueError('Invalid current menu-leaf proof')
    return {**receipt, 'html_decoding': record['html_decoding']}


def menu_fingerprint(reference, revision):
    """Bind the leaf interpretation to the observed base, reader and decoding policy."""
    proof = reference['menu_proof']
    return identity({'kind': 'menu_leaf', 'policy': 1, 'record_key': proof['record_key'],
        'semantic_digest': proof['semantic_digest'], 'url': reference['url'], 'reader_revision': revision,
        'html_decoding': reference['html_decoding']})


def require_menu_head(row, proof, revision):
    """Reject removed or changed leaves without invalidating unchanged siblings."""
    from collectors.html_encoding import current_decoding_identity
    retained = json.loads(row['payload']) if row is not None else None
    entry = retained.get('menu_map', {}).get(proof['menu_proof']['record_key']) if retained is not None else None
    if (not current_decoding_identity(proof['html_decoding']) or row is None or row['reader_revision'] != revision
            or retained['url'] != proof['url'] or entry is None
            or entry['semantic_digest'] != proof['menu_proof']['semantic_digest']
            or entry['html_decoding'] != proof['html_decoding']):
        raise RouteChanged('Institutional menu leaf is absent or changed in the current root')


def menu_inputs(receipt, revision):
    """Bound current-menu invalidation inputs to the acquired protocol's 500-row budget."""
    values = receipt.get('menu_map')
    if not isinstance(values, dict) or len(values) > 500:
        raise ValueError('Invalid bounded current menu map')
    inputs = set()
    for key, value in values.items():
        if (not isinstance(key, str) or re.fullmatch('[a-f0-9]{64}', key) is None
                or not isinstance(value, dict) or set(value) != {'semantic_digest', 'html_decoding'}
                or not isinstance(value['semantic_digest'], str) or re.fullmatch('[a-f0-9]{64}', value['semantic_digest']) is None
                or not isinstance(value['html_decoding'], dict)):
            raise ValueError('Invalid current menu semantic input')
        inputs.add(menu_fingerprint({'url': receipt['url'], 'menu_proof': {
            'record_key': key, 'semantic_digest': value['semantic_digest']}, 'html_decoding': value['html_decoding']}, revision))
    return inputs


def retain_menu_head(db, current, target, result):
    """Publish the observed menu and changed-leaf invalidations in one listing transaction."""
    from .ingestion_hierarchy_context import _invalidate_head, current_page_inputs
    pages = result.get('search_batch', {}).get('pages', [])
    if not pages and result['status'] == 'failed':
        return
    if len(pages) != 1:
        raise ValueError('Menu listing turn requires exactly one observed root')
    receipt = pages[0]
    new = menu_inputs(receipt, target['reader_revision'])
    key = (current['source_id'], receipt['requested_url'])
    db.execute("INSERT INTO ingestion_hierarchy_pages VALUES (?,?,0,0,'','','{}',0,0) ON CONFLICT DO NOTHING", key)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    previous = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix, key).fetchone()
    retained = json.loads(previous['payload'])
    old = current_page_inputs(retained, previous['reader_revision']) if previous['generation'] else set()
    for fingerprint in sorted(old ^ new):
        _invalidate_head(db, current['source_id'], receipt['requested_url'], previous['generation'], fingerprint)
    db.execute('''UPDATE ingestion_hierarchy_pages SET reader_revision=?,cycle_generation=?,sha256=?,archive_key=?,
        payload=?,updated_at=?,generation=generation+1 WHERE source_id=? AND page_url=?''',
        (target['reader_revision'], current['cycle_generation'], receipt['sha256'], receipt['archive_key'],
         encode(receipt), int(time.time()), *key))
