"""Translate durable candidate jobs into admission, bounded inspection and identity merge handoffs."""
import time

from .ingestion_admission import admit_record
from .ingestion_merge import merge_workspaces
from .ingestion_record_context import record_context, require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, transaction
from .job_queue import Acknowledged, verify_lease


def admit_candidate(repo, job):
    """Preserve an unresolved candidate as bounded inspection work instead of cancelling its discovery."""
    if not isinstance(job, dict) or job.get('kind') != 'ingestion_admission':
        raise ValueError('Invalid candidate admission job')
    try:
        context = record_context(repo, job)
        if context['definition']['config'].get('authority_directory') is True:
            from .ingestion_directory import discover_directory_record
            return discover_directory_record(repo, job, context)
        document = context['definition']['config'].get('document', {})
        isolated_html = document.get('isolated') is True and bool(document.get('html_class') or document.get('html_tag'))
        if context['publisher']['kind'] == 'gazette' and context['record']['record_type'] == 'publication' and not isolated_html:
            from .ingestion_edition_acquisition import request_edition_acquisition
            return request_edition_acquisition(repo, job, context)
        result = admit_record(repo, job)
        if result is not None:
            return result
        with transaction(repo) as db:
            guard_routes(db, job['kind'], job['payload'])
            require_record_context(db, context)
            verify_lease(db, job)
            db.execute('''UPDATE worker_jobs SET kind='ingestion_inspection',state='queued',attempts=0,
                lease_token=NULL,lease_until=NULL,available_at=?,last_error='candidate_identity_needs_bounded_inspection'
                WHERE id=?''', (int(time.time()), job['id']))
        return Acknowledged('waiting_inspection')
    except RouteChanged:
        if continue_new_record(repo, job):
            return Acknowledged('superseded')
        raise


def continue_new_record(repo, job):
    """Reschedule a newer record revision without reviving a revoked source route."""
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        row = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                         (job['payload']['source_id'], job['payload']['record_key'])).fetchone()
        if row is None or row['revision'] == job['payload']['record_revision']:
            return False
        verify_lease(db, job)
        payload = {**job['payload'], 'record_revision': row['revision']}
        db.execute('''UPDATE worker_jobs SET kind='ingestion_admission',state='queued',payload=?,attempts=0,
            available_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
            (encode(payload), int(time.time()), job['id']))
    return True


def merge_candidate_workspaces(repo, job):
    """Apply an internally evidenced identity merge under its durable queue and route lease."""
    if not isinstance(job, dict) or job.get('kind') != 'ingestion_merge' or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid candidate identity merge job')
    payload = job['payload']
    return merge_workspaces(repo, payload['alias_id'], payload['canonical_id'], payload['proof'], job=job)
