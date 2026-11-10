"""Pin database evidence for one page validation request without parsing the PDF."""
import json
import hashlib

from .ingestion_storage import identity
from collectors.archive import validate_archive_key
from .page_validation_store import _decode_decimals, _content_hash


def validate_request_snapshot(snapshot):
    """Validate the bounded document and source identities before database locking."""
    if not isinstance(snapshot, dict) or set(snapshot) != {'selection_generation', 'native_candidate_id', 'document', 'record_key', 'record_revision'}:
        raise ValueError('Validation snapshot fields are incomplete')
    if type(snapshot['selection_generation']) is not int or snapshot['selection_generation'] < 0:
        raise ValueError('Invalid selection generation')
    if (not isinstance(snapshot['document'], dict) or snapshot['document'].get('media_type') != 'application/pdf'
            or not isinstance(snapshot['record_key'], str) or not snapshot['record_key']
            or type(snapshot['record_revision']) is not int or snapshot['record_revision'] < 1):
        raise ValueError('Invalid document or source record')
    validate_archive_key(snapshot['document'].get('archive_key'), snapshot['document'].get('sha256'))


def validation_inputs(db, candidate_id, policy_id, snapshot, source_id):
    """Verify exact candidate, native, policy and source versions and return their snapshot."""
    validate_request_snapshot(snapshot)
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    rows = []
    for key in (candidate_id, snapshot['native_candidate_id']):
        row = db.execute('SELECT * FROM page_validation_candidates WHERE id=?', (key,)).fetchone()
        if row is None:
            raise ValueError('Missing candidate evidence')
        row = dict(row)
        content = _decode_decimals(json.loads(row['payload']))
        actual = identity({'domain':'dentro.page-candidate.v1', 'document_sha256':row['document_sha256'],
            'page':row['page'], 'stage':row['stage'], 'content_sha256':_content_hash(content),
            'extractor_revision':row['extractor_revision'], 'extractor_config_sha256':row['extractor_config_sha256']})
        if actual != key:
            raise ValueError('Candidate content changed')
        rows.append({name:row[name] for name in ('id','document_sha256','page','stage')})
    candidate, native = rows
    if (candidate['stage'] not in ('native','layout','ocr','vision') or native['stage'] != 'native'
            or (candidate['document_sha256'], candidate['page']) != (native['document_sha256'], native['page'])
            or snapshot['document'].get('sha256') != candidate['document_sha256']):
        raise ValueError('Wrong document, page or extraction stage')
    policy = db.execute('SELECT * FROM page_validation_policies WHERE id=?', (policy_id,)).fetchone()
    record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                        (source_id, snapshot['record_key'])).fetchone()
    if policy is None or record is None or record['revision'] != snapshot['record_revision']:
        raise ValueError('Policy or source evidence changed')
    if identity(json.loads(policy['payload'])) != policy_id:
        raise ValueError('Policy content changed')
    return {'candidates': rows, 'policy': dict(policy), 'record': {'revision':record['revision'],
        'payload_sha256':hashlib.sha256(record['payload'].encode()).hexdigest()}}
