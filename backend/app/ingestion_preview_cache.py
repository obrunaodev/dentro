"""Coalesce unowned public PDF acquisition without reusing another source's permission."""
import json
import time

from .ingestion_pdf import archived_pdf_path
from .ingestion_resources import register_resource
from .ingestion_storage import identifier, transaction
from .job_queue import LeaseLost, verify_lease
from .pdf_text import ExtractionError


FRESH_SECONDS = 900


def claim_preview(repo, job, context, require_preview):
    """Return current cached bytes, acquire their short fetch lease, or yield to its owner."""
    if not isinstance(job, dict) or not isinstance(context, dict) or not callable(require_preview):
        raise ValueError('Invalid shared preview acquisition')
    preview = job['payload']['linked_act']
    with transaction(repo) as db:
        require_preview(db, job, context)
        resource = register_resource(repo, context['source_id'], preview['proof']['url'], connection=db)
        db.execute('INSERT INTO ingestion_preview_fetches(resource_key) VALUES (?) ON CONFLICT DO NOTHING', (resource,))
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('SELECT * FROM ingestion_preview_fetches WHERE resource_key=?' + suffix, (resource,)).fetchone()
        cached = _current_document(db, resource, row)
        if cached is not None:
            return {'state': 'cached', 'document': cached, 'resource_key': resource}
        if row['owner'] is not None and row['lease_until'] > int(time.time()):
            return {'state': 'waiting', 'resource_key': resource}
        db.execute('UPDATE ingestion_preview_fetches SET owner=?,lease_until=? WHERE resource_key=?',
                   (job['lease_token'], int(time.time()) + 60, resource))
    return {'state': 'fetch', 'resource_key': resource}


def _current_document(db, resource, row):
    if row['document'] is None or row['fetched_at'] < int(time.time()) - FRESH_SECONDS:
        return None
    document = json.loads(row['document'])
    current = db.execute('''SELECT v.digest FROM ingestion_resource_state s JOIN resource_versions v
        ON v.resource_key=s.resource_key AND v.revision=s.raw_revision WHERE s.resource_key=?''', (resource,)).fetchone()
    if current is not None and current['digest'] != document['sha256']:
        return None
    try:
        archived_pdf_path(document)
    except (OSError, ValueError, ExtractionError):
        return None
    return document


def publish_preview(db, job, resource, document):
    """Publish only under the still-current fetch lease and worker ownership."""
    from .ingestion_storage import encode
    identifier(resource)
    if not isinstance(job, dict) or not isinstance(document, dict):
        raise ValueError('Invalid shared preview publication')
    verify_lease(db, job)
    row = db.execute('''UPDATE ingestion_preview_fetches SET document=?,fetched_at=?,owner=NULL,lease_until=0
        WHERE resource_key=? AND owner=? AND lease_until>? RETURNING resource_key''',
        (encode(document), int(time.time()), resource, job['lease_token'], int(time.time()))).fetchone()
    if row is None:
        raise LeaseLost('Preview fetch lease changed before commit')


def release_preview(repo, job, resource):
    """Release only this worker's fetch reservation after any failed request."""
    identifier(resource)
    if not isinstance(job, dict) or not isinstance(job.get('lease_token'), str):
        raise ValueError('Invalid shared preview release')
    with transaction(repo) as db:
        db.execute('UPDATE ingestion_preview_fetches SET owner=NULL,lease_until=0 WHERE resource_key=? AND owner=?',
                   (resource, job['lease_token']))
