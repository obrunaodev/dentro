"""Repair changed fact inputs through bounded scans of existing accepted pages."""
import json
import time

from .ingestion_fact_policy import fact_policy
from .ingestion_fact_context import fact_context
from .ingestion_facts import _pending_pages, _fact_dependencies
from .ingestion_continuation_context import continuation_token
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, transaction
from .ingestion_work import lock_association
from .job_queue import JobQueue


def dispatch_fact_refreshes(repo, sources, limit=100):
    """Rotate through selected associations and request only missing current-policy page facts."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid fact refresh scope or batch size')
    sources = sorted({identifier(source) for source in sources})
    if not sources:
        return []
    policy, jobs = fact_policy(repo), []
    remaining = limit
    for offset in range(0, len(sources), 500):
        rows = _refresh_candidates(repo, sources[offset:offset + 500], remaining)
        for row in rows:
            try:
                job = _refresh_association(repo, row['id'], policy['version'])
            except RouteChanged:
                continue
            if job is not None:
                jobs.append(job)
        remaining -= len(rows)
        if remaining == 0:
            break
    return jobs


def _refresh_candidates(repo, sources, limit):
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('facts','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='facts'" + suffix).fetchone()[0]
        source = repo._json_field(db, 'c.desired_input', 'source_id')
        sql = '''SELECT c.id FROM contest_resources c WHERE c.id>? AND ''' + source + ' IN (' + ','.join('?' for _ in sources) + ') ORDER BY c.id LIMIT ?'
        rows = db.execute(sql, (cursor, *sources, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(sql, ('', *sources, limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='facts'",
                   (rows[-1]['id'] if rows else '', int(time.time())))
    return rows


def _refresh_association(repo, association_id, policy_version):
    with transaction(repo) as db:
        row = db.execute('SELECT * FROM contest_resources WHERE id=?', (association_id,)).fetchone()
        if row is None:
            return None
        target = json.loads(row['desired_input'])
        permission = {field: row[field] for field in ('workspace_id', 'resource_key', 'unit_key')}
        if target.get('context', {}).get('permission') != permission:
            return None
        fence = capture_routes(db, ['shared-resources', 'source:' + target['source_id']], 'v2')
        payload = {'association_id': association_id, 'source_id': target['source_id'],
                   '_ingestion_fence': fence, 'fact_policy': policy_version}
        guard_routes(db, 'ingestion_facts', payload)
        require_resource_permission(db, target)
        current = lock_association(db, association_id)
        if current['desired_input'] != row['desired_input']:
            raise RouteChanged('Fact input changed during repair')
        document = immutable_input(db, current['resource_key'], target['semantic_generation'])['document']
        context = fact_context(db, dict(current), target)
        payload['fact_context'] = context['fingerprint']
        pending = _pending_pages(db, repo, current, document, policy_version, context['fingerprint'])
        if not pending:
            return None
        key = 'association_facts:' + association_id
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        previous = db.execute('SELECT id,state,payload FROM worker_jobs WHERE job_key=?' + suffix, (key,)).fetchone()
        previous_input = json.loads(previous['payload']) if previous is not None else {}
        # Compare the failed turn's observed inputs; missing facts or spent retries
        # alone must not reset an exhausted job's retry allowance.
        watched = previous_input.get('fact_dependencies', [])
        if not isinstance(watched, list) or len(watched) > 8 or any(not isinstance(item, dict)
                or type(item.get('page')) is not int or item['page'] < 1
                or item.get('stage') not in ('native', 'layout', 'ocr', 'vision', 'html')
                or 'token' not in item or not isinstance(item['token'], (str, type(None))) for item in watched):
            raise ValueError('Invalid retained fact dependency inputs')
        from .ingestion_validated_facts import validated_tokens
        tokens=validated_tokens(db,repo,current,document,[item['page'] for item in watched]) if watched and document['media_type']=='application/pdf' else None
        refreshed = [{**item, 'token': (tokens.get(item['page'],(None,None))[1] if tokens is not None else
                       continuation_token(db,repo,current,document,item['page'],item['stage']))} for item in watched]
        payload['fact_dependencies'] = refreshed if watched else _fact_dependencies(pending)
        job = JobQueue(repo).enqueue('ingestion_facts', key, payload, transaction=db)
        changed = (previous_input.get('fact_policy') != policy_version
                   or previous_input.get('fact_context') != context['fingerprint'] or refreshed != watched)
        if previous is not None and previous['state'] == 'dead' and changed:
            db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=0,available_at=?,
                last_error=NULL,lease_token=NULL,lease_until=NULL WHERE id=?''', (encode(payload), int(time.time()), previous['id']))
            job = previous['id']
        if job is not None:
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
                (current['workspace_id'],))
    return job
