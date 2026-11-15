"""Enumerate verified scoped listings one page at a time with atomic candidate handoffs."""
import json
import time
from datetime import datetime, timedelta, timezone

from collectors.registry import collect_target
from collectors.request_deadline import bounded_public_requests
from .catalog_window import BRAZIL, catalog_window
from .ingestion_authority import qualified_definition, require_authority
from .ingestion_discovery import retain_record
from .ingestion_registry import bind_observed_channel, reader_status, retain_listing_coverage
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .observation_storage import store_observation
from .publication_storage import prepare_encoded_observation
from .observation_operations import begin_write, complete_write


class ListingInputAdvanced(RuntimeError):
    """Yield when a listing cycle changes before its domain lock is acquired."""


def request_listing(repo, source_id, definition, lane='current', refresh_token=None, connection=None):
    """Coalesce daily or explicit refreshes without resetting an unfinished listing cursor."""
    identifier(source_id)
    if lane not in ('current', 'historical') or not isinstance(definition, dict) or refresh_token is not None and not isinstance(refresh_token, str):
        raise ValueError('Invalid scoped listing request')
    if refresh_token is not None:
        _timestamp(refresh_token)
    from contextlib import nullcontext
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
        publisher = require_authority(db, identifier(definition.get('registry_id')))
        bind_observed_channel(db, source_id, definition)
        reader = reader_status(db, source_id)
        if reader['state'] != 'enumeration_ready':
            raise RouteChanged('Listing requires a verified enumeration reader')
        qualified = qualified_definition(publisher)
        if 'research_context' in definition:
            qualified['research_context'] = definition['research_context']
        qualified['registry_id'] = publisher['id']
        now = datetime.now(timezone.utc)
        window = catalog_window(now)
        start = window['from_date'] if lane == 'historical' else max(window['from_date'], (now.astimezone(BRAZIL).date() - timedelta(days=7)).isoformat())
        target = {'source_id': source_id, 'definition': qualified, 'registry_id': publisher['id'],
            'reader_revision': reader['reader_revision'], 'refresh_token': refresh_token,
            'window': {'from_date': start, 'to_date': window['as_of']}, '_ingestion_fence': fence}
        return _request(db, repo, source_id, lane, target, now)


def _request(db, repo, source, lane, target, now):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    db.execute('''INSERT INTO ingestion_listing_requests(source_id,lane,desired_generation,payload,state)
        VALUES (?,?,0,'{}','idle') ON CONFLICT DO NOTHING''', (source, lane))
    row = db.execute('SELECT * FROM ingestion_listing_requests WHERE source_id=? AND lane=?' + suffix, (source, lane)).fetchone()
    old = json.loads(row['payload'])
    changed = any(old.get(key) != target[key] for key in ('definition', 'reader_revision', '_ingestion_fence'))
    token = target['refresh_token']
    forced = token is not None and (old.get('refresh_token') is None or _timestamp(token) > _timestamp(old['refresh_token']))
    pending = row['desired_generation'] > row['applied_generation']
    if pending and not changed and not forced:
        recovered = _recover_dead_current(db, row, old, target, now)
        if recovered is not None:
            return recovered
    daily = lane == 'current' and row['checked_at'] is not None and now - _timestamp(row['checked_at']) >= timedelta(days=1)
    recheck = False if changed or forced else _blocked_recheck_due(db, row, old, now)
    fresh = row['desired_generation'] == 0 or changed or forced or daily and not pending or recheck
    if fresh:
        restart = not pending or changed or row['state'] in ('blocked', 'failed')
        if restart:
            cycle = {'generation': row['desired_generation'] + 1, 'input': target}
        else:
            cycle = old['active_cycle']
        db.execute('''UPDATE ingestion_listing_requests SET desired_generation=desired_generation+1,payload=?,
            state=CASE WHEN state='running' THEN state ELSE 'ready' END,cursor=CASE WHEN ? THEN NULL ELSE cursor END,
            reason=NULL WHERE source_id=? AND lane=?''', (encode({**target, 'active_cycle': cycle}), restart, source, lane))
    if fresh or pending and row['state'] in ('ready', 'running'):
        payload = {'source_id': source, 'lane': lane, '_ingestion_fence': target['_ingestion_fence']}
        key = 'listing:' + source + ':' + lane
        JobQueue(repo).enqueue('ingestion_listing', key, payload, transaction=db)
        if fresh:
            db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=0,available_at=?,last_error=NULL,
                lease_token=NULL,lease_until=NULL WHERE job_key=? AND state<>'running' ''', (encode(payload), int(now.timestamp()), key))
    return row['desired_generation'] + int(fresh)


def _blocked_recheck_due(db, row, payload, now):
    if row['lane'] != 'current' or row['state'] != 'blocked':
        return False
    deadline = payload.get('blocked_recheck_after')
    if deadline is not None:
        return now >= _timestamp(deadline)
    # Older blocked rows have no reliable completion time. Set a future
    # maintenance deadline without inventing a successful publisher check.
    payload['blocked_recheck_after'] = (now + timedelta(days=1)).isoformat()
    db.execute('UPDATE ingestion_listing_requests SET payload=? WHERE source_id=? AND lane=?',
               (encode(payload), row['source_id'], row['lane']))
    return False


def _recover_dead_current(db, row, payload, target, now):
    if row['lane'] != 'current':
        return None
    key = 'listing:' + row['source_id'] + ':current'
    locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    job = db.execute('SELECT state,payload,updated_at FROM worker_jobs WHERE job_key=?' + locking, (key,)).fetchone()
    if job is None or job['state'] != 'dead' or now.timestamp() - job['updated_at'] < 86400:
        return None
    guard_routes(db, 'ingestion_listing', json.loads(job['payload']))
    generation = max(row['desired_generation'], payload['active_cycle']['generation'] + 1)
    desired = {**target, 'active_cycle': payload['active_cycle'], 'dead_recovery_generation': generation}
    if target['refresh_token'] is None and payload.get('refresh_token') is not None:
        desired['refresh_token'] = payload['refresh_token']
    # Resume the old frontier while retaining a single fresh-window request.
    # Queue updated_at bounds retry episodes; it is not a publisher check time.
    db.execute('''UPDATE ingestion_listing_requests SET state='ready',reason=NULL,desired_generation=?,payload=?
        WHERE source_id=? AND lane='current' ''', (generation, encode(desired), row['source_id']))
    db.execute('''UPDATE worker_jobs SET state='queued',attempts=0,available_at=?,updated_at=?,
        last_error=NULL,lease_token=NULL,lease_until=NULL WHERE job_key=? AND state='dead' ''',
        (int(now.timestamp()), int(now.timestamp()), key))
    return generation


def enumerate_listing(repo, job, collector=collect_target):
    """Persist one typed listing page, candidate jobs and its continuation in one transaction."""
    try:
        return _enumerate_page(repo, job, collector)
    except ListingInputAdvanced:
        JobQueue(repo).defer(job, 'Listing cycle advanced before its locked checkpoint', delay=1)
        return Acknowledged('deferred')


def _enumerate_page(repo, job, collector):
    with transaction(repo) as db:
        row, target = _context(db, job)
        from .ingestion_hierarchy_context import pinned_hierarchy_pages
        pinned_hierarchy_pages(db, row, target)
        verify_lease(db, job)
        db.execute("UPDATE ingestion_listing_requests SET state='running' WHERE source_id=? AND lane=?",
                   (row['source_id'], row['lane']))
    window = target['window']
    cursor = json.loads(row['cursor']) if row['cursor'] is not None else {
        'source': target['definition']['id'], 'start_date': window['from_date'], 'end_date': window['to_date'],
        'page': target['definition']['config'].get('pagination', {}).get('start', 1)}
    # The collector normalizes account-derived source IDs; preserve its ID in returned continuations.
    from collectors.registry import _research_source
    definition = _research_source(target['definition'])
    cursor['source'] = definition['id']
    started = datetime.now(timezone.utc).isoformat()
    with bounded_public_requests():
        result = collector(definition, search_cursor=cursor, page_limit=1, inventory_only=True,
                           document_limit=0, force_refresh=False)
    if not isinstance(result, dict) or not isinstance(result.get('observations'), list) or result.get('status') not in ('success', 'partial', 'failed'):
        raise ValueError('Listing reader returned an invalid batch')
    return _commit_page(repo, job, row, target, result, started)


def _context(db, job):
    if not isinstance(job, dict) or job.get('kind') != 'ingestion_listing' or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid listing job')
    guard_routes(db, job['kind'], job['payload'])
    source, lane = identifier(job['payload'].get('source_id')), job['payload'].get('lane')
    row = db.execute('SELECT * FROM ingestion_listing_requests WHERE source_id=? AND lane=?', (source, lane)).fetchone()
    if row is None:
        raise ValueError('Missing listing request')
    requested = json.loads(row['payload'])
    cycle = requested.get('active_cycle')
    if (not isinstance(cycle, dict) or type(cycle.get('generation')) is not int
            or not row['applied_generation'] < cycle['generation'] <= row['desired_generation']
            or not isinstance(cycle.get('input'), dict)):
        raise ValueError('Listing cycle requires an explicit compatible migration')
    target = cycle['input']
    publisher = require_authority(db, target['registry_id'])
    bind_observed_channel(db, source, target['definition'])
    reader = reader_status(db, source)
    if (reader['state'] != 'enumeration_ready' or reader['reader_revision'] != target['reader_revision']
            or qualified_definition(publisher) != {key: value for key, value in target['definition'].items() if key not in ('registry_id', 'research_context')}):
        raise RouteChanged('Listing publisher or recipe changed')
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    current = db.execute('SELECT * FROM ingestion_listing_requests WHERE source_id=? AND lane=?' + suffix, (source, lane)).fetchone()
    if current['payload'] != row['payload'] and json.loads(current['payload']).get('active_cycle') != cycle:
        raise ListingInputAdvanced('Listing cycle changed while acquiring authority locks')
    return {**dict(current), 'cycle_generation': cycle['generation']}, target


def _commit_page(repo, job, pinned, target, result, started):
    batch = result.get('search_batch', {})
    observations = result['observations']
    if any(not isinstance(item, dict) or 'record_type' not in item for item in observations):
        raise ValueError('Untyped observations cannot bypass listing admission')
    prepared = [(item, prepare_encoded_observation(encode(item)))
                for item in sorted(observations, key=lambda item: item['record_key'])]
    with transaction(repo) as db:
        current, desired = _context(db, job)
        publisher = require_authority(db, target['registry_id'])
        authority = publisher.get('authority_evidence', {})
        if authority.get('method') == 'archived_gazette_portal_edition':
            match = authority['match']
            prepared = [(item, storage) for item, storage in prepared
                        if item['record_key'] == match['record_key'] and item['url'] == match['detail_url']]
            observations = [item for item, _ in prepared]
        from .ingestion_hierarchy_context import retain_hierarchy_page
        retain_hierarchy_page(db, current, target, result)
        # Retain the old evidence if another force request arrived; it cannot satisfy that newer generation.
        if desired['reader_revision'] != target['reader_revision'] or desired['definition'] != target['definition']:
            raise RouteChanged('Listing reader changed before page commit')
        if batch.get('requested_window') and batch.get('listing_complete') is True:
            from .ingestion_registry import audit_listing_identities
            reason = audit_listing_identities(db, {**result, 'source': current['source_id']})
            if reason:
                batch.update(blocked=reason, failure=reason, listing_complete=False,
                             next_cursor=batch['pages'][0]['request_cursor'])
                batch['pages'][0]['next_cursor'] = batch['next_cursor']
                result.update(status='partial', sweep_complete=False,
                              limitation='Listing identity reconciliation did not prove completion.')
        summary = {key: value for key, value in result.items() if key != 'observations'}
        summary.update(collection_mode='ingestion_v2', source=job['payload']['source_id'],
                       observations_count=len(observations), refresh_generation=pinned['cycle_generation'])
        operation = begin_write(db, current['source_id'], 'typed_listing',
            {'target': target, 'cursor': pinned['cursor']},
            [storage.content.original_sha256 for _, storage in prepared], job=job,
            request={'source': current['source_id'], 'lane': current['lane'], 'generation': pinned['cycle_generation']})
        if operation['run_id'] is not None:
            raise ListingInputAdvanced('This exact listing page already committed; reload its checkpoint')
        run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
            (current['source_id'], result['status'], result['checked_at'], encode(summary)))
        records = []
        # Acquire record/channel locks before any candidate job row, consistently across listing runs.
        for item, storage in prepared:
            observation = store_observation(db, storage, run.lastrowid)
            revision = retain_record(db, current['source_id'], item, observation.observation_id)
            records.append((item['record_key'], revision))
        retain_listing_coverage(db, {**result, 'source': current['source_id']})
        for key, revision in records:
            request_record_admission(db, repo, current['source_id'], key, revision, target['_ingestion_fence'], current['lane'])
        verify_lease(db, job)
        outcome = _finish_page(db, job, current, pinned, target, batch, result, started)
        complete_write(db, operation, run.lastrowid)
        return outcome


def request_record_admission(db, repo, source, key, revision, fence, lane):
    """Coalesce one typed record's admission inside its listing or gazette checkpoint transaction."""
    identifier(source)
    identifier(key)
    if type(revision) is not int or revision < 1 or lane not in ('current', 'historical'):
        raise ValueError('Invalid candidate admission handoff')
    row = db.execute('SELECT outcome,kind FROM discovery_records WHERE source_id=? AND record_key=?', (source, key)).fetchone()
    if row['kind'] in ('navigation', 'listing') or row['outcome'] not in ('needs_inspection', 'enumerated'):
        return
    payload = {'source_id': source, 'record_key': key, 'record_revision': revision, 'lane': lane, '_ingestion_fence': fence}
    job_key = 'admission:' + source + ':' + key
    JobQueue(repo).enqueue('ingestion_admission', job_key, payload, transaction=db)
    current = db.execute('SELECT state,payload FROM worker_jobs WHERE job_key=?', (job_key,)).fetchone()
    if current is not None and current['state'] != 'running' and json.loads(current['payload'])['record_revision'] != revision:
        db.execute('''UPDATE worker_jobs SET kind='ingestion_admission',state='queued',payload=?,attempts=0,
            available_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE job_key=?''',
            (encode(payload), int(time.time()), job_key))


def _finish_page(db, job, current, pinned, target, batch, result, started):
    changed = current['desired_generation'] > pinned['cycle_generation']
    blocked = batch.get('blocked') is not None
    failed = result['status'] == 'failed' or batch.get('failure') is not None and not blocked
    following = batch.get('next_cursor')
    finished = not failed and not blocked and following is None and batch.get('listing_complete') is True
    if following is None and not finished and not failed:
        blocked = True
    exhausted = job['attempts'] >= job['max_attempts']
    payload = json.loads(current['payload'])
    recovering = payload.get('dead_recovery_generation') == current['desired_generation'] and changed
    promote = changed and (finished or blocked or failed and not recovering)
    state = ('ready' if promote else 'failed' if failed and exhausted else 'ready' if failed else 'blocked' if blocked else 'idle' if finished else 'ready')
    reason = result.get('limitation', 'Listing failed') if failed else (batch['blocked'] if batch.get('blocked') else 'pagination_unproven') if blocked else None
    completed = pinned['cycle_generation'] if finished else current['applied_generation']
    hierarchy_terminal = (target['definition']['config'].get('record_reader', {}).get('mode') == 'institution_hierarchy'
                          and blocked and following is not None)
    cursor = None if promote or finished else encode(following) if hierarchy_terminal else pinned['cursor'] if failed or blocked else encode(following)
    if blocked and reason == 'pagination_history_missing' and pinned['cursor'] is not None and not promote:
        # Old cursors have no count proof; replay the same frozen window, retaining prior records.
        payload['pagination_replay'] = {'previous_page': json.loads(pinned['cursor'])['page'], 'started_at': started}
        state, reason, cursor = 'ready', 'pagination_history_replay', None
    if state == 'blocked' and current['lane'] == 'current':
        payload['blocked_recheck_after'] = (_timestamp(started) + timedelta(days=1)).isoformat()
    if promote:
        following_input = {key: value for key, value in payload.items() if key != 'active_cycle'}
        payload['active_cycle'] = {'generation': current['desired_generation'], 'input': following_input}
    db.execute('''UPDATE ingestion_listing_requests SET state=?,applied_generation=?,cursor=?,checked_at=?,reason=?,payload=?
        WHERE source_id=? AND lane=?''', (state, completed, cursor, started if finished else current['checked_at'], reason,
        encode(payload), current['source_id'], current['lane']))
    queue_state = 'dead' if state == 'failed' else 'cancelled' if state == 'blocked' else 'succeeded' if state == 'idle' else 'queued'
    db.execute('''UPDATE worker_jobs SET state=?,attempts=?,available_at=?,lease_token=NULL,lease_until=NULL,
        last_error=?,updated_at=? WHERE id=?''', (queue_state, job['attempts'] if failed and not promote else 0,
        int(time.time()) + (min(3600, 30 * 2 ** (job['attempts'] - 1)) if failed and not promote else 0), reason, int(time.time()), job['id']))
    if finished and target['refresh_token'] is not None:
        db.execute('''UPDATE collection_refresh_requests SET completed_at=? WHERE source_id=?
            AND requested_at<=? AND completed_at IS NULL''', (started, current['source_id'], target['refresh_token']))
    if finished and current['lane'] == 'current':
        from .ingestion_resource_refresh import request_source_refresh
        request_source_refresh(db, None, current['source_id'], started, target['_ingestion_fence'],
                               force=target['refresh_token'] is not None)
    return Acknowledged(state)


def _timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError('Listing refresh clock must include a timezone')
    return parsed.astimezone(timezone.utc)
