"""Download verified gazette editions before any concurso workspace exists."""
import json
import time

from .ingestion_fetch import request_fetch
from .catalog_window import catalog_window
from .ingestion_gazette import register_edition, schedule_edition
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_resources import register_resource
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identity, transaction
from .ingestion_storage import identifier
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_edition_acquisition(repo, job, context):
    """Atomically retain an exact edition relationship and its shared download or cached-byte handoff."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict) or not isinstance(context, dict) or not isinstance(context.get('record'), dict):
        raise ValueError('Invalid edition acquisition request')
    record = context['record']
    url = record.get('document_url') or record['url']
    lane = job['payload'].get('lane', 'current')
    if context['publisher']['kind'] != 'gazette' or record['record_type'] not in ('publication', 'unresolved') or lane not in ('current', 'historical'):
        raise ValueError('Only an evidenced edition listing can request gazette acquisition')
    if record.get('document_url') is not None and not any(link['url'] == url for link in record['observed_links']):
        raise ValueError('Gazette edition link is absent from its original record')
    window = catalog_window()
    if record.get('published_at') is not None and not window['from_date'] <= record['published_at'] <= window['as_of']:
        return _retain_outside_window(repo, job, context)
    period = record['published_at'][:4] if record.get('published_at') is not None else 'undated'
    partition = context['channel_id'] + ':' + lane + ':' + period
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        resource = register_resource(repo, context['source_id'], url, connection=db)
        key = identity({'resource': resource, 'channel': context['channel_id'], 'partition': partition,
                        'reader_revision': context['reader_revision']})
        payload = {'registry_id': context['registry_id'], 'reader_revision': context['reader_revision'],
                   'url': url, '_ingestion_fence': job['payload']['_ingestion_fence']}
        db.execute('''INSERT INTO ingestion_edition_requests VALUES (?,?,?,?,?,?,?,?,0)
            ON CONFLICT(id) DO UPDATE SET source_id=excluded.source_id,record_key=excluded.record_key,
            record_revision=excluded.record_revision,payload=excluded.payload''',
            (key, resource, context['source_id'], context['record_key'], context['record_revision'], partition, lane, encode(payload)))
        state = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
        if state['raw_revision']:
            JobQueue(repo).enqueue('ingestion_edition_ready', 'edition_ready:' + key,
                {'edition_request_id': key, 'source_id': context['source_id'], '_ingestion_fence': job['payload']['_ingestion_fence']}, transaction=db)
        else:
            request_fetch(repo, resource, context['source_id'], 1, connection=db)
        verify_lease(db, job)
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,last_error=NULL,updated_at=? WHERE id=?",
                   (int(time.time()), job['id']))
    return Acknowledged('edition_inventoried')


def _retain_outside_window(repo, job, context):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        verify_lease(db, job)
        db.execute("UPDATE discovery_records SET outcome='outside_window' WHERE source_id=? AND record_key=?",
                   (context['source_id'], context['record_key']))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL WHERE id=?", (job['id'],))
    return Acknowledged('outside_window')


def edition_download_context(repo, job, url):
    """Resolve only literal edition evidence when no concurso-owned document grant exists yet."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict) or not isinstance(url, str):
        raise ValueError('Invalid edition download request')
    identifier(job['payload'].get('resource_key'))
    with repo.connection() as db:
        rows = db.execute('SELECT * FROM ingestion_edition_requests WHERE resource_key=? ORDER BY id LIMIT 32',
                          (job['payload']['resource_key'],)).fetchall()
    for row in rows:
        try:
            context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'])
            with transaction(repo) as db:
                context.update(edition_request_id=row['id'], permission_fence=capture_routes(db,
                    ['shared-resources', 'source:' + context['source_id']], 'v2'))
                require_edition_permission(db, context, row['resource_key'], url)
                verify_lease(db, job)
            return context
        except RouteChanged:
            continue
    raise RouteChanged('No current official listing authorizes this edition download')


def require_edition_permission(db, context, resource, url):
    """Revalidate an exact gazette edition relationship without treating it as concurso ownership."""
    if not isinstance(context, dict) or not isinstance(context.get('edition_request_id'), str):
        raise ValueError('Invalid gazette acquisition context')
    identifier(resource)
    publisher = require_record_context(db, context)
    row = db.execute('SELECT * FROM ingestion_edition_requests WHERE id=?', (context['edition_request_id'],)).fetchone()
    if (row is None or publisher['kind'] != 'gazette' or row['resource_key'] != resource
            or row['source_id'] != context['source_id'] or row['record_key'] != context['record_key']
            or row['record_revision'] != context['record_revision'] or json.loads(row['payload'])['url'] != url
            or (context['record'].get('document_url') or context['record']['url']) != url):
        raise RouteChanged('Gazette edition evidence was revoked or changed')


def materialize_edition(repo, job, request):
    """Register and schedule an edition index idempotently from already shared immutable bytes."""
    if not isinstance(request, dict):
        raise ValueError('Invalid edition materialization request')
    with repo.connection() as db:
        state = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?', (request['resource_key'],)).fetchone()
    context = evidence_context(repo, request['source_id'], request['record_key'], request['record_revision'])
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_edition_permission(db, {**context, 'edition_request_id': request['id']}, request['resource_key'], json.loads(request['payload'])['url'])
        index = register_edition(repo, request['source_id'], request['record_key'], request['resource_key'],
            state['raw_revision'], request['partition_key'], lane=request['lane'], connection=db)
        db.execute('UPDATE ingestion_edition_requests SET applied_raw=? WHERE id=?', (state['raw_revision'], request['id']))
        if index is not None:
            schedule_edition(repo, index, connection=db)
        verify_lease(db, job)
    return index


def materialize_cached_edition(repo, job):
    """Acknowledge a cached-edition handoff after its idempotent index request is durable."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid cached-edition job')
    identifier(job['payload'].get('edition_request_id'))
    with repo.connection() as db:
        row = db.execute('SELECT * FROM ingestion_edition_requests WHERE id=?', (job['payload']['edition_request_id'],)).fetchone()
    if row is None:
        raise ValueError('Missing cached-edition request')
    materialize_edition(repo, job, dict(row))
    with transaction(repo) as db:
        verify_lease(db, job)
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL WHERE id=?", (job['id'],))
    return Acknowledged('edition_ready')
