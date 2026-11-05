"""Separate immutable section archive proof from current semantic root membership."""
import json
import re
import time

from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identity


def section_reference(record):
    """Read an explicit section proof without turning the entire root into its owned content."""
    receipt = record.get('listing_evidence', {})
    proof = receipt.get('section_proof')
    if proof is None:
        return None
    if (not isinstance(proof, dict) or set(proof) != {'kind', 'policy', 'url', 'record_key', 'locator', 'semantic_path', 'semantic_digest'}
            or proof['kind'] != 'html_section' or type(proof['policy']) is not int or proof['policy'] != 1 or proof['url'] != receipt.get('url')
            or proof['record_key'] != record.get('record_key') or record.get('record_locator') != {
                'kind': 'html_section', 'locator': proof['locator'], 'semantic_path': proof['semantic_path'],
                'semantic_digest': proof['semantic_digest']}
            or not isinstance(proof['semantic_digest'], str) or re.fullmatch('[a-f0-9]{64}', proof['semantic_digest']) is None
            or not isinstance(proof['locator'], list) or len(proof['locator']) > 48
            or any(type(index) is not int or index < 0 for index in proof['locator'])
            or not isinstance(proof['semantic_path'], list) or not 1 <= len(proof['semantic_path']) <= 48
            or any(not isinstance(value, str) or not value or len(value) > 2000 for value in proof['semantic_path'])
            or not isinstance(record.get('html_decoding'), dict)):
        raise ValueError('Invalid section root membership proof')
    return {**receipt, 'html_decoding': record['html_decoding']}


def section_fingerprint(reference, revision):
    """Bind the stable section identity, interpreted content and actual relative-link base."""
    proof = reference['section_proof']
    return identity({'kind': 'html_section', 'policy': 1, 'record_key': proof['record_key'],
        'semantic_digest': proof['semantic_digest'], 'url': reference['url'], 'reader_revision': revision,
        'html_decoding': reference['html_decoding']})


def require_section_head(row, proof, revision):
    """Reject a removed section while allowing an unchanged section under fresh root bytes."""
    from collectors.html_encoding import current_decoding_identity
    retained = json.loads(row['payload']) if row is not None else None
    entry = retained.get('section_map', {}).get(proof['section_proof']['record_key']) if retained is not None else None
    if (not current_decoding_identity(proof['html_decoding']) or row is None or row['reader_revision'] != revision or retained['url'] != proof['url'] or entry is None
            or entry['semantic_digest'] != proof['section_proof']['semantic_digest']
            or entry['html_decoding'] != proof['html_decoding']):
        raise RouteChanged('Institutional section is absent or changed in the current root')


def section_inputs(receipt, revision):
    """Return bounded group inputs rather than treating one root archive as one concurso."""
    values = receipt.get('section_map')
    if not isinstance(values, dict) or len(values) > 32:
        raise ValueError('Invalid bounded current section map')
    inputs = []
    for key, value in values.items():
        if (not isinstance(key, str) or not key.startswith('section:') or len(key) > 240
                or not isinstance(value, dict) or set(value) != {'semantic_digest', 'html_decoding'}
                or not isinstance(value['semantic_digest'], str) or re.fullmatch('[a-f0-9]{64}', value['semantic_digest']) is None
                or not isinstance(value['html_decoding'], dict)):
            raise ValueError('Invalid current section semantic input')
        inputs.append(section_fingerprint({'url': receipt['url'], 'section_proof': {
            'record_key': key, 'semantic_digest': value['semantic_digest']}, 'html_decoding': value['html_decoding']}, revision))
    return set(inputs)


def retain_section_head(db, current, target, result):
    """Publish an observed root and its changed-group invalidations in one listing transaction."""
    from .ingestion_hierarchy_context import _invalidate_head, page_fingerprint
    pages = result.get('search_batch', {}).get('pages', [])
    if not pages and result['status'] == 'failed':
        return
    if len(pages) != 1:
        raise ValueError('Section listing turn requires exactly one observed root')
    receipt = pages[0]
    new = section_inputs(receipt, target['reader_revision'])
    key = (current['source_id'], receipt['requested_url'])
    db.execute("INSERT INTO ingestion_hierarchy_pages VALUES (?,?,0,0,'','','{}',0,0) ON CONFLICT DO NOTHING", key)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    previous = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix, key).fetchone()
    retained = json.loads(previous['payload'])
    old = (section_inputs(retained, previous['reader_revision']) if 'section_map' in retained else {
        page_fingerprint(retained, previous['reader_revision'])}) if previous['generation'] else set()
    for fingerprint in sorted(old ^ new):
        _invalidate_head(db, current['source_id'], receipt['requested_url'], previous['generation'], fingerprint)
    db.execute('''UPDATE ingestion_hierarchy_pages SET reader_revision=?,cycle_generation=?,sha256=?,archive_key=?,
        payload=?,updated_at=?,generation=generation+1 WHERE source_id=? AND page_url=?''',
        (target['reader_revision'], current['cycle_generation'], receipt['sha256'], receipt['archive_key'],
         encode(receipt), int(time.time()), *key))
