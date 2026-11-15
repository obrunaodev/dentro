"""Share URL downloads while preserving each publication's independent evidence chain."""
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from collectors.transport import transport_url
from .job_queue import JobQueue, verify_lease
from .observation_inputs import observation_input, recheck_input

REFRESH_SECONDS = 86400


def normalized_resource_url(url):
    """Normalize transport aliases without changing query order or document identifiers."""
    parsed = urlsplit(transport_url(url))
    host = parsed.hostname.lower()
    if ':' in host:
        host = '[' + host + ']'
    path = re.sub(r'%[0-9a-fA-F]{2}', lambda match: match[0].upper(), parsed.path or '/')
    return urlunsplit(('https', host, path, parsed.query, ''))


def register_link(repo, source_id, observation, parent_url, url, transaction=None, refresh_after=0,
                  observation_token=None):
    """Share a URL fetch while retaining source-specific publication origins."""
    from contextlib import nullcontext
    if (not isinstance(source_id, str) or not isinstance(observation, dict)
            or type(observation.get('id')) is not int or not isinstance(observation.get('url'), str)
            or not isinstance(parent_url, str) or type(refresh_after) is not int or refresh_after < 0):
        raise ValueError('Invalid linked resource origin')
    url = normalized_resource_url(url)
    queue, now = JobQueue(repo), int(time.time())
    with (repo.connection() if transaction is None else nullcontext(transaction)) as db:
        if not hasattr(db, 'raw') and not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        if hasattr(db, 'raw'):
            # The URL may not have a row yet; a row lock alone cannot serialize first registration.
            db.execute('SELECT pg_advisory_xact_lock(?)',
                       (int.from_bytes(hashlib.sha256(url.encode()).digest()[:8], 'big', signed=True),))
        existing = db.execute('SELECT resource_key FROM linked_resources WHERE url=? ORDER BY resource_key LIMIT 1',
                              (url,)).fetchone()
        key = existing['resource_key'] if existing else hashlib.sha256(url.encode()).hexdigest()
        notice = [observation.get('institution'), observation.get('notice_identifiers', []),
                  observation.get('diary_origin', {}).get('act_url')]
        origin = hashlib.sha256(json.dumps([key, source_id, observation['url'], parent_url, notice], sort_keys=True).encode()).hexdigest()
        db.execute('''INSERT INTO linked_resources(resource_key,source_id,url) VALUES (?,?,?)
            ON CONFLICT DO NOTHING''', (key, source_id, url))
        locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT * FROM linked_resources WHERE resource_key=?' + locking, (key,)).fetchone()
        if observation_token is not None:
            recheck_input(db, observation_token, observation['id'], source_id)
        db.execute('''INSERT INTO linked_resource_origins
            (origin_key,resource_key,observation_id,publication_url,parent_url) VALUES (?,?,?,?,?)
            ON CONFLICT(origin_key) DO NOTHING''', (origin, key, observation['id'], observation['url'], parent_url))
        if (resource['document'] is not None and now - resource['checked_at'] < REFRESH_SECONDS
                and resource['checked_at'] >= refresh_after):
            _enqueue_attachment(queue, db, origin, key, json.loads(resource['document']))
            return 0
        payload = {'source_id': source_id, 'url': url, 'resource_key': key,
                   'observation_id': observation['id'], 'discovered_from': parent_url}
        from .contest_workspaces import workspace_origin
        kind = ('contest_download' if os.environ.get('DENTRO_CONTEST_FIRST') == '1'
                and workspace_origin(db, source_id, observation['url']) else 'document_links')
        existing_job = db.execute('SELECT state,payload FROM worker_jobs WHERE job_key=?', ('documenturl:' + key,)).fetchone()
        if existing_job and existing_job['state'] == 'cancelled':
            recovery = json.loads(existing_job['payload']).get('fetch_recovery', {})
            if recovery.get('outcome') in ('excluded', 'unresolved', 'needs_reader', 'needs_authority') and now - recovery['checked_at'] < REFRESH_SECONDS:
                return 0
        if kind == 'contest_download' and existing_job and existing_job['state'] == 'queued':
            db.execute("UPDATE worker_jobs SET kind='contest_download' WHERE job_key=? AND state='queued'", ('documenturl:' + key,))
        return int(queue.enqueue(kind, 'documenturl:' + key, payload,
                                 priority=30, transaction=db) is not None)


def _enqueue_attachment(queue, db, origin_key, resource_key, document, content_changed=False):
    revision = hashlib.sha256(document['archive_key'].encode()).hexdigest()
    key = f'documentattach:{origin_key}:{revision}'
    # Rechecking unchanged bytes must not repeat every publication attachment.
    if content_changed or db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is None:
        kind = 'document_link_attach'
        if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
            from .contest_workspaces import workspace_origin
            origin = db.execute('''SELECT s.source_id,o.publication_url FROM linked_resource_origins o
                JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
                WHERE o.origin_key=?''', (origin_key,)).fetchone()
            if origin and workspace_origin(db, origin['source_id'], origin['publication_url']):
                kind = 'contest_attach'
        queue.enqueue(kind, key, {'origin_key': origin_key,
            'resource_key': resource_key}, priority=30, transaction=db)


def store_linked_resource(repo, job, document):
    """Commit fetched content and all current attachment jobs under the fetch lease."""
    if not isinstance(document, dict) or not isinstance(document.get('archive_key'), str):
        raise ValueError('Invalid fetched resource')
    payload = job.get('payload') if isinstance(job, dict) else None
    if not isinstance(payload, dict) or not isinstance(payload.get('resource_key'), str):
        raise ValueError('Invalid resource fetch job')
    key, now = payload['resource_key'], int(time.time())
    with repo.connection() as reader:
        with_origin = observation_input(reader, payload['observation_id'], payload['source_id'])
    if with_origin is None:
        raise ValueError('Missing fetched publication origin')
    with repo.connection() as db:
        # Use the same resource/job lock order as registration to avoid lock inversion.
        locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT * FROM linked_resources WHERE resource_key=?' + locking, (key,)).fetchone()
        recovered = document.get('fetch_recovery', {})
        requested = recovered.get('requested_url') if recovered.get('outcome') == 'recovered' else document.get('url')
        if (resource is None or resource['url'] != normalized_resource_url(requested)
                or resource['url'] != normalized_resource_url(payload.get('url'))):
            raise ValueError('Fetched content does not match its resource')
        if normalized_resource_url(document['url']) != resource['url']:
            from .fetch_recovery import authorized_recovery
            archive = os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))
            if not authorized_recovery(payload['source_id'], document, payload['url'], json.loads(with_origin['payload']), archive):
                raise ValueError('Fetched replacement has no verified publication chain')
        verify_lease(db, job)
        recheck_input(db, with_origin['storage_token'], payload['observation_id'], payload['source_id'])
        content_changed = (resource['document'] is not None
                           and json.loads(resource['document'])['archive_key'] != document['archive_key'])
        db.execute('UPDATE linked_resources SET document=?,checked_at=? WHERE resource_key=?',
                   (json.dumps(document, ensure_ascii=False), now, key))
        origins = db.execute('SELECT origin_key FROM linked_resource_origins WHERE resource_key=?', (key,)).fetchall()
        queue = JobQueue(repo)
        for origin in origins:
            _enqueue_attachment(queue, db, origin['origin_key'], key, document, content_changed)


def attachment_resource(repo, job):
    """Resolve a leased attachment to its shared content and immutable publication origin."""
    payload = job.get('payload')
    if (not isinstance(payload, dict) or not isinstance(payload.get('origin_key'), str)
            or not isinstance(payload.get('resource_key'), str)):
        raise ValueError('Invalid resource attachment')
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('''SELECT o.observation_id,o.parent_url,s.source_id,r.url,r.document
            FROM linked_resource_origins o JOIN linked_resources r ON r.resource_key=o.resource_key
            JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
            WHERE o.origin_key=? AND r.resource_key=?''',
            (payload['origin_key'], payload['resource_key'])).fetchone()
    if row is None or row['document'] is None:
        raise ValueError('Missing linked resource content')
    return ({'observation_id': row['observation_id'], 'discovered_from': row['parent_url'],
             'source_id': row['source_id'], 'url': row['url']}, json.loads(row['document']))
