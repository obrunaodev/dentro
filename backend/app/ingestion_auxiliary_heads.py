"""Retain auxiliary semantic heads and fence current institution-approved event membership."""
import json
import re
import time

from collectors.archive import validate_archive_key
from collectors.auxiliary_api import validate_descriptor
from collectors.auxiliary_event_records import event_semantic, event_recipe_digest
from collectors.html_encoding import current_decoding_identity
from .ingestion_auxiliary_context import require_auxiliary_parent
from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identity


def auxiliary_reference(record):
    """Validate immutable DOM/API references without treating an API as a legal publisher."""
    if not isinstance(record, dict):
        raise ValueError('Invalid auxiliary record')
    receipt = record.get('listing_evidence', {})
    proof = receipt.get('auxiliary_proof')
    if proof is None:
        return None
    if (not isinstance(proof, dict) or proof.get('kind') != 'auxiliary_event' or type(proof.get('policy')) is not int or proof['policy'] != 1
            or proof.get('record_key') != record.get('record_key')
            or record.get('record_locator') != {'kind': 'auxiliary_event', 'semantic_digest': proof.get('semantic_digest')}
            or not isinstance(proof.get('semantic_digest'), str) or re.fullmatch('[a-f0-9]{64}', proof['semantic_digest']) is None):
        raise ValueError('Invalid auxiliary event membership proof')
    descriptor = validate_descriptor(proof['descriptor'])
    if receipt['url'] != descriptor['canonical_page_url'] or event_recipe_digest(descriptor) != proof['recipe_digest']:
        raise ValueError('Auxiliary recipe differs from its canonical page proof')
    if event_semantic(descriptor, record.get('title'), record.get('observed_links')) != proof['semantic_digest']:
        raise ValueError('Auxiliary exposed event fields differ from their semantic proof')
    validate_archive_key(receipt['archive_key'], receipt['sha256'])
    validate_archive_key(proof['api']['archive_key'], proof['api']['sha256'])
    return {**receipt, 'html_decoding': record['html_decoding']}


def auxiliary_fingerprint(reference, revision):
    """Bind semantic event membership to current reader, parent, script recipe and decoder."""
    proof = reference['auxiliary_proof']
    return identity({'kind': 'auxiliary_event', 'policy': 1, 'record_key': proof['record_key'],
        'semantic_digest': proof['semantic_digest'], 'recipe_digest': proof['recipe_digest'],
        'url': reference['url'], 'reader_revision': revision, 'html_decoding': reference['html_decoding']})


def auxiliary_inputs(receipt, revision):
    """Read an explicit zero-or-one current event map, never a platform-wide catalogue."""
    if not isinstance(receipt, dict):
        raise ValueError('Invalid auxiliary head receipt')
    proof = receipt.get('auxiliary_proof')
    if not isinstance(proof, dict):
        raise ValueError('Auxiliary head requires its explicit reviewed recipe proof')
    descriptor = validate_descriptor(proof['descriptor'])
    if receipt.get('url') != descriptor['canonical_page_url'] or event_recipe_digest(descriptor) != proof.get('recipe_digest'):
        raise ValueError('Current auxiliary map recipe binding changed')
    values = receipt.get('auxiliary_map')
    if not isinstance(values, dict) or len(values) > 1:
        raise ValueError('Invalid bounded auxiliary event map')
    if receipt.get('auxiliary_qualified') is False:
        return set()
    inputs = set()
    for key, value in values.items():
        if (not isinstance(key, str) or re.fullmatch('auxiliary:[a-f0-9]{64}', key) is None
                or not isinstance(value, dict) or set(value) != {'semantic_digest', 'recipe_digest', 'parent', 'html_decoding'}
                or any(not isinstance(value[name], str) or re.fullmatch('[a-f0-9]{64}', value[name]) is None
                       for name in ('semantic_digest', 'recipe_digest'))
                or not current_decoding_identity(value['html_decoding'])
                or key != proof['record_key'] or value['semantic_digest'] != proof['semantic_digest']
                or value['recipe_digest'] != proof['recipe_digest'] or value['parent'] != descriptor['parent']):
            raise ValueError('Invalid current auxiliary semantic input')
        inputs.add(auxiliary_fingerprint({'url': receipt['url'], 'auxiliary_proof': {
            'record_key': key, **value}, 'html_decoding': value['html_decoding']}, revision))
    return inputs


def require_auxiliary_head(db, source, revision, record):
    """Check the current institutional edge and event head before consuming cached evidence."""
    reference = auxiliary_reference(record)
    if reference is None:
        raise ValueError('Auxiliary consumption requires an explicit event proof')
    proof = reference['auxiliary_proof']
    _require_source_parent(db, source, revision, proof['descriptor'])
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix,
                     (source, reference['requested_url'])).fetchone()
    require_auxiliary_reference(db, source, revision, reference, row)


def require_auxiliary_reference(db, source, revision, reference, row):
    """Fence an already field-validated record reference against its current head."""
    if not isinstance(reference, dict) or not isinstance(reference.get('auxiliary_proof'), dict):
        raise ValueError('Invalid auxiliary current-head reference')
    _require_source_parent(db, source, revision, reference['auxiliary_proof']['descriptor'])
    retained = json.loads(row['payload']) if row is not None else None
    expected = auxiliary_fingerprint(reference, revision)
    if (row is None or row['reader_revision'] != revision or retained['url'] != reference['url']
            or not current_decoding_identity(reference['html_decoding'])
            or expected not in auxiliary_inputs(retained, revision)):
        raise RouteChanged('Auxiliary event is absent or changed in the current canonical page')


def retain_auxiliary_head(db, source, revision, cycle, receipt):
    """Atomically retain a qualified observed map and queue old/new semantic invalidations."""
    from .ingestion_hierarchy_context import _invalidate_head, current_page_inputs
    if not isinstance(source, str) or not source or type(revision) is not int or revision < 1 or type(cycle) is not int or cycle < 1:
        raise ValueError('Invalid auxiliary head scope')
    gap = receipt.get('auxiliary_dependency_gap')
    if gap is not None:
        _retain_dependency_gap(db, source, revision, cycle, receipt)
        return
    new = auxiliary_inputs(receipt, revision)
    proof = receipt['auxiliary_proof']
    _require_source_parent(db, source, revision, proof['descriptor'])
    key = (source, receipt['requested_url'])
    db.execute("INSERT INTO ingestion_hierarchy_pages VALUES (?,?,0,0,'','','{}',0,0) ON CONFLICT DO NOTHING", key)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    previous = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix, key).fetchone()
    old_receipt = json.loads(previous['payload'])
    old = set()
    if previous['generation']:
        old = auxiliary_inputs(old_receipt, previous['reader_revision']) if 'auxiliary_map' in old_receipt else current_page_inputs(old_receipt, previous['reader_revision'])
    for fingerprint in sorted(old ^ new):
        _invalidate_head(db, source, receipt['requested_url'], previous['generation'], fingerprint)
    db.execute('''UPDATE ingestion_hierarchy_pages SET reader_revision=?,cycle_generation=?,sha256=?,archive_key=?,
        payload=?,updated_at=?,generation=generation+1 WHERE source_id=? AND page_url=?''',
        (revision, cycle, receipt['sha256'], receipt['archive_key'], encode(receipt), int(time.time()), *key))


def _require_source_parent(db, source, revision, descriptor):
    from .ingestion_registry import reader_status
    require_auxiliary_parent(db, descriptor)
    reader = reader_status(db, source)
    channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone()
    if (reader['state'] != 'enumeration_ready' or reader['reader_revision'] != revision or channel is None
            or json.loads(channel['payload'])['registry_source_id'] != descriptor['parent']['registry_id']):
        raise RouteChanged('Auxiliary head source is not the current approved reader channel')


def _retain_dependency_gap(db, source, revision, cycle, observation):
    from .ingestion_hierarchy_context import _invalidate_head, current_page_inputs
    gap = observation['auxiliary_dependency_gap']
    descriptor = validate_descriptor(gap['descriptor'])
    from collectors.archive import read_public_archive
    from collectors.http_cache import _ResponseBody
    from collectors.auxiliary_api import transport_receipt, observed_script_count
    bodies = {}
    for name, url in (('shell', descriptor['canonical_page_url']), ('script', descriptor['script']['url'])):
        evidence = gap[name]
        _, raw = read_public_archive(evidence['archive_key'], evidence['sha256'], 2 * 1024 * 1024)
        bodies[name] = _ResponseBody(raw, evidence)
        transport_receipt(bodies[name], url, 2 * 1024 * 1024)
    if gap['reason'] == 'reviewed_script_digest_changed':
        if gap['script']['sha256'] == descriptor['script']['sha256']:
            raise ValueError('Dependency gap requires actually changed successful script bytes')
    elif gap['reason'] == 'reviewed_script_reference_changed':
        if observed_script_count(descriptor, bodies['shell']) == 1:
            raise ValueError('Dependency gap requires actually absent or ambiguous script reference')
    else:
        raise ValueError('Unsupported observed auxiliary dependency gap')
    _require_source_parent(db, source, revision, descriptor)
    key = (source, observation['requested_url'])
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    previous = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix, key).fetchone()
    if previous is None:
        # No previously qualified event exists to withdraw; the durable source
        # run still carries this observed dependency failure and its originals.
        return
    payload = json.loads(previous['payload'])
    old = current_page_inputs(payload, previous['reader_revision'])
    for fingerprint in sorted(old):
        _invalidate_head(db, source, observation['requested_url'], previous['generation'], fingerprint)
    retained = {**payload, 'auxiliary_qualified': False, 'auxiliary_dependency_gap': gap}
    db.execute('''UPDATE ingestion_hierarchy_pages SET reader_revision=?,cycle_generation=?,payload=?,
        updated_at=?,generation=generation+1 WHERE source_id=? AND page_url=?''',
        (revision, cycle, encode(retained), int(time.time()), *key))
