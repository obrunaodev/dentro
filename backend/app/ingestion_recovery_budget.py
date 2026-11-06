"""Account for explicit recovery allowances without resetting discovery or input history."""
import json
import time

from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import identifier, identity, transaction
from .job_queue import verify_lease
from .linked_resources import normalized_resource_url


POLICY = 1


def reserve_recovery(repo, job, context, *, seconds=0, fetches=0):
    """Reserve from a separate 120-second/two-fetch allowance, retaining discovery history."""
    if (not isinstance(job, dict) or not isinstance(context, dict)
            or not isinstance(job.get('payload'), dict)
            or any(job['payload'].get(field) != context.get(field)
                   for field in ('source_id', 'record_key', 'record_revision'))
            or not ('linked_act' in job['payload'] or 'relationship_recovery' in job['payload'])
            or type(seconds) is not int or not 0 <= seconds <= 120
            or type(fetches) is not int or not 0 <= fetches <= 2 or seconds + fetches == 0):
        raise ValueError('Invalid recovery reservation')
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        verify_lease(db, job)
        queued = db.execute('SELECT payload FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
        if json.loads(queued['payload']) != job['payload']:
            raise RouteChanged('Recovery input changed before its reservation')
        record = db.execute('SELECT outcome,workspace_id,budget FROM discovery_records WHERE source_id=? AND record_key=?',
                            (context['source_id'], context['record_key'])).fetchone()
        if record['outcome'] != 'admitted' or record['workspace_id'] is None:
            raise RouteChanged('Recovery requires an admitted record')
        input_key = _document_input(db, job)
        key = identity({'source': context['source_id'], 'record': context['record_key'],
                        'revision': context['record_revision'], 'policy': POLICY, 'input': input_key})
        db.execute('''INSERT INTO ingestion_recovery_allowances
            (id,source_id,record_key,record_revision,policy,input_key,original_budget,updated_at)
            VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
            (key, context['source_id'], context['record_key'], context['record_revision'], POLICY, input_key, record['budget'], int(time.time())))
        updated = db.execute('''UPDATE ingestion_recovery_allowances SET seconds=seconds+?,fetches=fetches+?,updated_at=?
            WHERE id=? AND seconds+?<=120 AND fetches+?<=2 RETURNING seconds,fetches''',
            (seconds, fetches, int(time.time()), key, seconds, fetches)).fetchone()
    return updated is not None


def _document_input(db, job):
    preview = job['payload'].get('linked_act')
    if not isinstance(preview, dict) or 'document' not in preview:
        return ''
    document = preview['document']
    from .ingestion_pdf import archived_pdf_path
    archived_pdf_path(document)
    if 'raw_revision' in preview:
        resource = identifier(preview.get('resource_key'))
        revision = preview['raw_revision']
        if type(revision) is not int or revision < 1:
            raise ValueError('Invalid replacement recovery input')
        row = db.execute('''SELECT s.raw_revision,v.digest FROM ingestion_resource_state s JOIN resource_versions v
            ON v.resource_key=s.resource_key AND v.revision=s.raw_revision WHERE s.resource_key=?''', (resource,)).fetchone()
        if row is None or row['raw_revision'] != revision or row['digest'] != document['sha256']:
            raise RouteChanged('Replacement recovery requires current immutable resource bytes')
    # Immutable bytes own their CPU allowance; A→B→A returns to A's spent history.
    return identity({'url': normalized_resource_url(document['url']), 'digest': document['sha256']})
