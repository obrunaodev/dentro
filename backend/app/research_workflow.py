"""Turn account geography into automatically maintained crawler subscriptions."""
import json
import os
import time
from datetime import datetime, timezone

from reference_data import source_directory
from .collection import configured_targets
from .job_queue import JobQueue, verify_lease
from .source_registry import SourceRegistry
from .discovery_registry import discovery_job


def request_research(repo, owner, force=False):
    """Queue source selection independently of HTTP and prioritize an explicit update."""
    if type(owner) is not int or type(force) is not bool:
        raise ValueError('Invalid research request')
    key = 'research:' + str(owner)
    queue = JobQueue(repo)
    payload = {'owner_id': owner, 'force': force,
               'preferences_updated_at': repo.get_region_preferences(owner)['updated_at']}
    previous = queue.get(key)
    if previous and previous['state'] == 'dead':
        queue.retry(previous['id'])
    queue.enqueue('research', key, payload, priority=80 if force else 10)
    if force:
        queue.promote(key, payload)
    return {'queued': True}


def research_status(repo, owner):
    """Expose the account's source-selection progress without private queue payloads."""
    if type(owner) is not int:
        raise ValueError('Invalid research owner')
    job = JobQueue(repo).get('research:' + str(owner))
    sources = configured_targets(repo, owner)
    preferences = repo.get_region_preferences(owner)
    entries = matching_sources(repo, preferences) if preferences['configured'] else []
    from .ingestion_account_status import account_ingestion_issues
    from .ingestion_account_coverage import account_ingestion_coverage
    from .ingestion_inventory_ledger import account_inventory_ledger
    return {'state': job['state'] if job else 'not_started', 'source_count': len(sources),
            'pending_sources': sum(entry['authority_status'] == 'pending' for entry in entries),
            'unreadable_sources': sum(entry['authority_status'] != 'pending' and entry['definition'] is None for entry in entries),
            'ingestion_blocks': _selected_ingestion_blocks(repo, sources),
            'ingestion_issues': account_ingestion_issues(repo, sources),
            'ingestion_v2': account_ingestion_coverage(repo, sources),
            'inventory_ledger': account_inventory_ledger(repo, preferences),
            'last_error': job['last_error'] if job else None,
            'updated_at': job['updated_at'] if job else None}


def _selected_ingestion_blocks(repo, sources):
    selected = {source['id']: source for source in sources}
    blocks = []
    with repo.connection() as db:
        shared = db.execute("SELECT mode FROM ingestion_routes WHERE id='shared-resources'").fetchone()
        controlled = shared is not None and shared['mode'] != 'legacy'
        limitation = 'block.reason IS NOT NULL' if controlled else "route.mode='v2' AND block.reason IS NOT NULL"
        ids = ['source:' + source for source in selected]
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            rows = db.execute('''SELECT route.id,route.mode,route.updated_at AS route_updated,
                block.reason,block.updated_at FROM ingestion_routes route LEFT JOIN ingestion_dispatch_blocks block
                ON route.id='source:' || block.source_id WHERE route.id IN ('''
                + ','.join('?' for _ in batch) + ") AND (route.mode IN ('paused','shadow') OR " + limitation + ')',
                tuple(batch)).fetchall()
            source_ids = [key.removeprefix('source:') for key in batch]
            if controlled:
                rows += db.execute('''SELECT 'source:' || block.source_id AS id,NULL AS mode,NULL AS route_updated,
                    block.reason,block.updated_at FROM ingestion_dispatch_blocks block
                    WHERE block.source_id IN (''' + ','.join('?' for _ in source_ids) + ''') AND NOT EXISTS (
                        SELECT 1 FROM ingestion_routes route WHERE route.id='source:' || block.source_id)''', tuple(source_ids)).fetchall()
            for row in rows:
                reason = row['reason'] or ''
                category = ('route' if row['mode'] in ('paused', 'shadow') else 'reader' if 'reader' in reason.lower() else 'authority' if 'authority' in reason.lower()
                            else 'registry' if 'registry identity' in reason.lower() else 'route' if 'route' in reason.lower()
                            else 'other')
                source_id = row['id'].removeprefix('source:')
                source = selected[source_id]
                blocks.append({'source_id': source_id, 'label': source['label'], 'url': source['url'],
                               'category': category, 'checked_at': row['route_updated'] if row['mode'] in ('paused', 'shadow') else row['updated_at']})
    return sorted(blocks, key=lambda item: (item['label'], item['source_id']))


def matching_sources(repo, preferences, authority=('seeded', 'approved', 'pending')):
    """Select registry entries by account boundaries before sending evidence to the model."""
    if not isinstance(preferences, dict) or not isinstance(authority, tuple) or not authority:
        raise ValueError('Invalid source selection scope')
    registry = SourceRegistry(repo)
    scopes = preferences.get('scopes', [])
    states = [state['code'] for state in preferences.get('states', [])]
    cities = [city['id'] for state in preferences.get('states', []) for city in state['cities']]
    clauses, values = ['1=0'], []
    for scope, column, identities in (('federal', None, []), ('state', 'state', states), ('municipal', 'municipality_id', cities)):
        if scope in scopes and (column is None or identities):
            clauses.append('(jurisdiction=?' + (f' AND {column} IN (' + ','.join('?' for _ in identities) + ')' if column else '') + ')')
            values.extend([scope, *identities])
    with repo.connection() as db:
        rows = db.execute('SELECT payload,revision,authority_status FROM registry_sources WHERE authority_status IN (' +
                          ','.join('?' for _ in authority) + ') AND (' + ' OR '.join(clauses) + ')', (*authority, *values))
        entries = [{**json.loads(row['payload']), 'revision': row['revision'],
                    'authority_status': row['authority_status']} for row in rows]
    metadata = registry.dataset('official_sources.json')
    return source_directory(preferences, dataset={**metadata, 'sources': entries})['items']


def select_research_sources(repo, job):
    """Use current preferences and persist only sources approved for the requested territory."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict) or type(job['payload'].get('owner_id')) is not int:
        raise ValueError('Invalid research job')
    owner = job['payload']['owner_id']
    preferences = repo.get_region_preferences(owner)
    if not preferences['configured']:
        return None
    entries = matching_sources(repo, preferences)
    _queue_unreadable_sources(repo, entries, job['payload'].get('force', False))
    _prioritize_scope(repo, preferences, job['payload'].get('force', False))
    pending = _queue_assessments(repo, entries, job['payload'].get('force', False))
    entries = matching_sources(repo, preferences, ('seeded', 'approved'))
    definitions = []
    for entry in entries:
        if entry['definition'] is not None:
            definition = {**entry['definition'], 'registry_id': entry['id']}
            if definition['enabled'] and definition['id'] not in {item['id'] for item in definitions}:
                definitions.append(definition)
    # Automatic scope selection grows with the verified institution inventory; worker
    # concurrency, rather than an arbitrary source-count cutoff, bounds execution.
    if not _save_selection(repo, job, preferences, definitions):
        return None
    sources = configured_targets(repo, owner)
    if job['payload'].get('force') and sources:
        repo.queue_collection_refresh(owner, [source['id'] for source in sources])
    return {'source_count': len(sources), 'candidates_assessed': pending}


def _save_selection(repo, job, preferences, definitions):
    owner = job['payload']['owner_id']
    with repo.connection() as db:
        verify_lease(db, job)
        # A save during model inference must not attach the old region's sources to the new search.
        row = db.execute('''INSERT INTO user_collection_sources(user_id,payload,updated_at)
            SELECT ?,?,? WHERE EXISTS (SELECT 1 FROM user_region_preferences WHERE user_id=? AND updated_at=?)
            ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at
            RETURNING user_id''', (owner, json.dumps(definitions, ensure_ascii=False),
            datetime.now(timezone.utc).isoformat(), owner, preferences['updated_at'])).fetchone()
    return row is not None


def dispatch_research(repo, queue, now):
    """Reconcile active scopes periodically as discovery adds or validates sources."""
    if type(now) is not int:
        raise ValueError('Invalid research dispatch time')
    jobs = []
    for preferences in repo.active_region_preferences():
        owner = preferences['user_id']
        previous = queue.get('research:' + str(owner))
        changed = previous is None or previous['payload'].get('preferences_updated_at') != preferences['updated_at']
        if previous and not changed and now - previous['updated_at'] < 300:
            continue
        payload = {'owner_id': owner, 'force': changed, 'preferences_updated_at': preferences['updated_at']}
        job = queue.enqueue('research', 'research:' + str(owner), payload, priority=80 if changed else 10)
        if job:
            jobs.append(job)
    return jobs


def _prioritize_scope(repo, preferences, force):
    queue = JobQueue(repo)
    with repo.connection() as db:
        targets = [dict(row) for row in db.execute(
            'SELECT id,payload FROM discovery_targets' +
            ('' if force else " WHERE next_check_at<=?"),
            () if force else (int(time.time()),))]
    states = {state['code'] for state in preferences['states']}
    cities = {city['id'] for state in preferences['states'] for city in state['cities']}
    for target in targets:
        scope = json.loads(target['payload'])
        if (scope['jurisdiction'] not in preferences['scopes']
                or scope['kind'] != 'directory' and scope['branch'] not in preferences['branches']):
            continue
        if scope['jurisdiction'] == 'state' and scope['state'] not in states:
            continue
        if scope['jurisdiction'] == 'municipal' and scope['municipality_id'] not in cities:
            continue
        kind, key = discovery_job(target['id'], scope['kind'])
        payload = {'target_id': target['id']}
        queue.enqueue(kind, key, payload, priority=80 if force else 50)
        if force:
            queue.promote(key, payload)


def _queue_unreadable_sources(repo, entries, force):
    from .source_validation import VALIDATOR_VERSION
    queue, now = JobQueue(repo), int(time.time())
    with repo.connection() as db:
        due = {row['source_id'] for row in db.execute(
            'SELECT source_id FROM source_validation_tasks WHERE next_check_at<=?', (now,))}
    for entry in entries:
        if entry['definition'] is not None or entry['authority_status'] not in ('seeded', 'approved'):
            continue
        validation = entry.get('protocol_validation', {})
        stale = validation.get('validator_version') != VALIDATOR_VERSION
        if not force and not stale and entry['id'] not in due:
            continue
        key, payload = 'source_validation:' + entry['id'], {'source_id': entry['id'], 'validator_version': VALIDATOR_VERSION}
        previous = queue.get(key)
        if previous and previous['state'] == 'dead':
            same_validator = previous['payload'].get('validator_version') == VALIDATOR_VERSION
            if not force and same_validator and now - previous['updated_at'] < 86400:
                continue
            queue.retry(previous['id'])
            queue.promote(key, payload)
        queue.enqueue('source_validation', key, payload, priority=80 if force else 50)
        if force:
            queue.promote(key, payload)


def _queue_assessments(repo, entries, force):
    from .source_agent import AGENT_VERSION, directory_candidate
    queue, pending = JobQueue(repo), 0
    model = os.environ.get('DENTRO_SOURCE_MODEL', 'qwen3:30b-a3b')
    for entry in entries:
        if directory_candidate(entry):
            continue
        assessment = entry.get('agent_assessment')
        due = (assessment is None or assessment.get('version') != AGENT_VERSION
               or assessment.get('model') != model or time.time() - assessment['checked_at'] >= 86400)
        if entry['authority_status'] != 'pending' or not due or pending >= 10:
            continue
        key = 'source_assessment:' + entry['id']
        previous = queue.get(key)
        if previous and previous['state'] == 'dead':
            if not force and time.time() - previous['updated_at'] < 86400:
                continue
            queue.retry(previous['id'])
        queue.enqueue('source_assessment', key, {'source_id': entry['id']}, priority=50)
        pending += 1
    return pending
