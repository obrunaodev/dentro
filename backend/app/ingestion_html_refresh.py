"""Repair obsolete HTML interpretations in finite CPU jobs while preserving immutable raw versions."""
import json
import sys
import time

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive
from collectors.html_encoding import restore_html_body
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_html import HTML_POLICY, current_html_projection
from .ingestion_permissions import require_fetch_permission
from .ingestion_record_context import evidence_context
from .ingestion_resource_handoffs import request_handoff
from .ingestion_resources import immutable_input, store_version
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identity, locked_row, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def dispatch_html_refreshes(repo, sources, limit=32):
    """Rotate through current selected HTML resources without reviving exhausted policy inputs."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('Invalid HTML repair scope')
    if not sources:
        return []
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('html_encoding','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='html_encoding'" + suffix).fetchone()[0]
        position = json.loads(cursor) if cursor else {'resource': '', 'grant': ''}
        if (not isinstance(position, dict) or set(position) != {'resource', 'grant'}
                or any(not isinstance(value, str) or len(value) > 240 for value in position.values())):
            raise ValueError('Invalid persisted HTML repair cursor')
        after_resource, after_grant = position['resource'], position['grant']
        rows = db.execute('''SELECT state.resource_key,state.semantic_generation,grant_row.id AS grant_id,
            grant_row.source_id,grant_row.record_key,grant_row.record_revision
            FROM ingestion_resource_state state JOIN resource_semantics semantic ON semantic.resource_key=state.resource_key
            AND semantic.generation=state.semantic_generation JOIN resource_versions version ON version.resource_key=state.resource_key
            AND version.revision=state.raw_revision JOIN ingestion_resource_grants grant_row ON grant_row.resource_key=state.resource_key
            AND grant_row.active=1 WHERE version.media_type='text/html'
            AND (state.resource_key>? OR state.resource_key=? AND grant_row.id>?)
            ORDER BY state.resource_key,grant_row.id LIMIT ?''',
            (after_resource, after_resource, after_grant, limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='html_encoding'",
                   (encode({'resource': rows[-1]['resource_key'], 'grant': rows[-1]['grant_id']}) if rows else '', int(time.time())))
    jobs = []
    for row in rows:
        if row['source_id'] not in sources:
            continue
        try:
            job = _request_refresh(repo, row)
        except ArchiveEvidenceUnavailable:
            _record_archive_gap(repo, row)
            continue
        except RouteChanged:
            continue
        with transaction(repo) as db:
            db.execute('DELETE FROM ingestion_html_refresh_gaps WHERE resource_key=? AND grant_id=?',
                       (row['resource_key'], row['grant_id']))
        if job is not None:
            jobs.append(job)
    return jobs


def _request_refresh(repo, row):
    context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'])
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
        context.update(grant_id=row['grant_id'], permission_fence=fence)
        url = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (row['resource_key'],)).fetchone()[0]
        require_fetch_permission(db, context, row['resource_key'], url)
        projection = json.loads(db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?',
            (row['resource_key'], row['semantic_generation'])).fetchone()[0])
        declared = context['definition']['config'].get('document', {})
        if (current_html_projection(projection) and projection.get('selector') == {
                'tag': declared.get('html_tag'), 'class': declared.get('html_class')}):
            return None
        row = {**dict(row), 'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition'])}
        gap = db.execute('SELECT 1 FROM ingestion_html_refresh_gaps WHERE resource_key=? AND grant_id=?',
                         (row['resource_key'], row['grant_id'])).fetchone()
        if gap is not None:
            document = immutable_input(db, row['resource_key'], row['semantic_generation'])['document']
            read_public_archive(document['archive_key'], document['sha256'], 10 * 1024 * 1024)
        input_key = _input_identity(row, fence)
        key = 'html_encoding:' + input_key
        existing = db.execute('SELECT id FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if existing is not None:
            episode = db.execute('''SELECT episode.failed_job_id,episode.recovery_job_id,job.state
                FROM ingestion_html_refresh_recoveries episode JOIN worker_jobs job ON job.id=episode.failed_job_id
                WHERE episode.input_key=?''', (input_key,)).fetchone()
            if gap is None or episode is None or episode['state'] != 'dead' or episode['recovery_job_id'] is not None:
                return None
            key = 'html_encoding_recovery:' + identity({'input': input_key, 'failed_job': episode['failed_job_id']})

        payload = {**dict(row), 'url': url, '_ingestion_fence': fence,
                   'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition'])}
        job_id = JobQueue(repo).enqueue('ingestion_html_refresh', key, payload, transaction=db)
        if existing is not None:
            db.execute('UPDATE ingestion_html_refresh_recoveries SET recovery_job_id=? WHERE input_key=?',
                       (job_id, input_key))
        return job_id


def refresh_html(repo, job):
    """Rebuild one declared projection from its archived bytes inside the shared CPU admission pool."""
    try:
        return _refresh_html(repo, job)
    except ArchiveEvidenceUnavailable:
        _record_archive_gap(repo, job['payload'], job)
        raise


def _input_identity(row, fence):
    return identity({'resource': row['resource_key'], 'generation': row['semantic_generation'],
        'policy': HTML_POLICY, 'grant': row['grant_id'], 'fence': fence,
        'source': row['source_id'], 'record': row['record_key'], 'record_revision': row['record_revision'],
        'reader_revision': row['reader_revision'], 'definition_hash': row['definition_hash']})


def _record_archive_gap(repo, row, job=None):
    with transaction(repo) as db:
        if job is not None:
            guard_routes(db, job['kind'], job['payload'])
            verify_lease(db, job)
        db.execute('''INSERT INTO ingestion_html_refresh_gaps VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(resource_key,grant_id) DO UPDATE SET source_id=excluded.source_id,
            record_key=excluded.record_key,record_revision=excluded.record_revision,semantic_generation=excluded.semantic_generation,reason=excluded.reason,updated_at=excluded.updated_at''',
            (row['resource_key'], row['grant_id'], row['source_id'], row['record_key'],
             row['record_revision'], row['semantic_generation'], 'archive_missing_or_corrupt', int(time.time())))
        if job is not None:
            db.execute('''INSERT INTO ingestion_html_refresh_recoveries VALUES (?,?,NULL)
                ON CONFLICT(input_key) DO UPDATE SET failed_job_id=excluded.failed_job_id,recovery_job_id=NULL''',
                (_input_identity(row, row['_ingestion_fence']), job['id']))


def _refresh_html(repo, job):
    target = job['payload']
    context = evidence_context(repo, target['source_id'], target['record_key'], target['record_revision'])
    context.update(grant_id=target['grant_id'], permission_fence=target['_ingestion_fence'])
    with transaction(repo) as db:
        _require_input(db, job, context)
        document = immutable_input(db, target['resource_key'], target['semantic_generation'])['document']
        projection = json.loads(db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?',
            (target['resource_key'], target['semantic_generation'])).fetchone()[0])
    if projection.get('kind') != 'declared_html_body' or not isinstance(projection.get('selector'), dict):
        raise ValueError('Archived HTML has no declared projection selector')
    path, body = read_public_archive(document['archive_key'], document['sha256'], 10 * 1024 * 1024)
    from collectors.html_encoding import encoding_evidence
    decoding = encoding_evidence(restore_html_body(body, document))
    selector = {key: value for key, value in context['definition']['config'].get('document', {}).items()
                if key in ('html_tag', 'html_class')}
    if not selector:
        raise ValueError('Current reader no longer declares an HTML content boundary')
    pinned = {'resource': target['resource_key'], 'generation': target['semantic_generation'],
              'selector': selector, 'encoding_evidence': decoding, 'policy': HTML_POLICY}
    subject = ready_subject(repo, 'inspection', identity(pinned), pinned, target['source_id'])
    turn = admit_turn(repo, job, subject, 'inspection', pinned)
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt = None
    try:
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_html_refresh',
            str(path), target['url'], json.dumps(selector), json.dumps(decoding)])
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            raise ValueError('Archived HTML interpretation failed within its CPU turn')
        fresh = json.loads(output['output'])
        if (not isinstance(fresh, dict) or fresh.get('kind') != 'declared_html_body'
                or not isinstance(fresh.get('text'), str) or not 1 <= len(fresh['text']) <= 10 * 1024 * 1024
                or fresh.get('selector') != {'tag': selector.get('html_tag'), 'class': selector.get('html_class')}
                or not isinstance(fresh.get('tree'), dict) or not isinstance(fresh.get('links'), list)
                or fresh.get('html_decoding') != {key: value for key, value in decoding.items() if key != 'sha256'}
                or fresh.get('policy_version') != HTML_POLICY):
            raise ValueError('HTML repair returned another decoding input')
        with transaction(repo) as db:
            _require_input(db, job, context)
            version = store_version(db, target['resource_key'], document, fresh, HTML_POLICY)
            request_handoff(db, repo, target['resource_key'], version['raw_revision'], target)
            db.execute('DELETE FROM ingestion_html_refresh_gaps WHERE resource_key=? AND grant_id=?',
                       (target['resource_key'], target['grant_id']))
            db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       (int(time.time()), job['id']))
        return Acknowledged('html_requalified')
    finally:
        if receipt is not None:
            finish_turn(repo, turn, 'finished', None)
        else:
            abandon_unlaunched_turn(repo, job, turn, 'waiting', 'html_encoding_requires_revalidation')


def _require_input(db, job, context):
    guard_routes(db, job['kind'], job['payload'])
    if (context['reader_revision'] != job['payload']['reader_revision']
            or identity(context['definition']) != job['payload']['definition_hash']):
        raise RouteChanged('HTML decoding reader changed before repair')
    require_fetch_permission(db, context, job['payload']['resource_key'], job['payload']['url'])
    state = locked_row(db, 'ingestion_resource_state', 'resource_key', job['payload']['resource_key'])
    if state['semantic_generation'] != job['payload']['semantic_generation']:
        raise RouteChanged('HTML interpretation was superseded')
    verify_lease(db, job)


def main():
    """Project one archived HTML document under the supervisor's physical CPU deadline."""
    from collectors.html_encoding import ArchivedHtmlBody
    from .ingestion_html import scoped_html_projection
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(10 * 1024 * 1024 + 1)
    projection = scoped_html_projection(ArchivedHtmlBody(body, json.loads(sys.argv[4])), sys.argv[2], json.loads(sys.argv[3]))
    print(encode(projection), flush=True)


if __name__ == '__main__':
    main()
