"""Schedule durable work without performing network collection in the scheduler process."""
import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .collection import configured_targets
from .job_queue import JobQueue
from .postgres import open_repository
from .scheduler import due_sources, _backfill_due
from .source_registry import SourceRegistry
from .discovery_registry import DiscoveryRegistry, discovery_job
from .research_workflow import dispatch_research
from .extraction_jobs import dispatch_extraction
from .document_facts import dispatch_document_facts
from .publication_jobs import dispatch_publication_reassessment
from .catalog_projection import dispatch_catalog
from .ingestion_storage import IngestionContention


def dispatch(repo, now=None):
    """Deduplicate due collection, historical, and nationwide verification jobs in persistent storage."""
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError('Dispatcher time must include a timezone')
    queue = JobQueue(repo, clock=lambda: now.timestamp())
    if os.environ.get('DENTRO_STORED_COVERAGE') == '1':
        previous = queue.get('catalog_metrics')
        if previous is None or previous['state'] == 'succeeded' and now.timestamp() - previous['updated_at'] >= 300:
            queue.enqueue('catalog_metrics', 'catalog_metrics', {}, priority=10)
    from .processing_recovery import backfill_recovery
    with repo.connection() as db:
        route = db.execute("SELECT mode FROM ingestion_routes WHERE id='shared-resources'").fetchone()
    legacy_processing = route is None or route['mode'] == 'legacy'
    if legacy_processing:
        backfill_recovery(repo, queue)
        dispatch_extraction(repo, queue, int(now.timestamp()))
        if os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') == '1':
            dispatch_document_facts(repo, queue)
    active = {entry['id']: entry for entry in configured_targets(repo)}
    due = set(due_sources(repo, now))
    requests = repo.pending_collection_refreshes()
    requested = {entry['source_id'] for entry in requests}
    backfills = repo.backfill_progress()
    attempts = {item['source_id']: item['last_attempt'] for item in repo.source_status()}
    snapshot = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'public/catalog.json'))
    enqueued = dispatch_publication_reassessment(repo, queue) if legacy_processing else []
    enqueued += dispatch_catalog(repo, snapshot, int(now.timestamp()))
    with repo.connection() as db:
        v2_sources = {row['id'].removeprefix('source:') for row in db.execute(
            "SELECT id FROM ingestion_routes WHERE mode='v2' AND id LIKE ?", ('source:%',)).fetchall()}
    for source_id, definition in active.items():
        from .ingestion_source_owner import source_owner
        owner = 'v2' if source_id in v2_sources else source_owner(repo, source_id, definition)
        if owner == 'blocked':
            continue
        if owner == 'v2':
            v2_sources.add(source_id)
            from .ingestion_dispatch import dispatch_source
            refresh = max((entry['requested_at'] for entry in requests if entry['source_id'] == source_id), default=None)
            enqueued.extend(dispatch_source(repo, source_id, definition, refresh))
            continue
        attempt = attempts.get(source_id)
        if os.environ.get('DENTRO_AGENT_ENABLED', '1') == '1' and definition.get('registry_id') and attempt and (attempt['status'] == 'failed' or attempt.get('listing_status') == 'failed'):
            from .source_repair import request_source_repair
            request_source_repair(repo, definition['registry_id'], priority=40)
        historical = definition['config'].get('backfill') is True and _backfill_due(backfills.get(source_id), now)
        previous = queue.get('collection:' + source_id)
        exhausted = previous is not None and previous['state'] == 'dead' and now.timestamp() - previous['updated_at'] >= 3600
        if source_id not in due and not historical and not exhausted:
            continue
        mode = ('backfill' if historical and source_id not in requested and
                (source_id not in due or previous is not None and previous['payload']['mode'] == 'daily') else 'daily')
        refresh = max((entry['requested_at'] for entry in requests if entry['source_id'] == source_id), default=None)
        payload = {'source_id': source_id, 'mode': mode, 'refresh_requested_at': refresh}
        if source_id in requested and previous and 'lookback_days' in previous['payload']:
            payload['lookback_days'] = previous['payload']['lookback_days']
        if previous and previous['state'] == 'dead' and (
                now.timestamp() - previous['updated_at'] >= 3600
                or refresh and refresh != previous['payload'].get('refresh_requested_at')):
            queue.retry(previous['id'])
        # Historical enumeration must keep a turn while document queues continuously refill daily work.
        job = queue.enqueue('collection', 'collection:' + source_id, payload,
                            priority=100 if source_id in requested else 20)
        if source_id in requested:
            queue.promote('collection:' + source_id, payload)
        if job:
            enqueued.append(job)
    previous = queue.get('history')
    if previous is None or now.timestamp() - previous['updated_at'] >= 60:
        job = queue.enqueue('history', 'history', {}, priority=30)
        if job:
            enqueued.append(job)
    for source_id in SourceRegistry(repo).due(int(now.timestamp())):
        job = queue.enqueue('coverage', 'coverage:' + source_id, {'source_id': source_id}, priority=-20)
        if job:
            enqueued.append(job)
    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
        with repo.connection() as db:
            unfinished = db.execute('SELECT complete FROM workspace_scan WHERE id=1').fetchone()['complete'] == 0
        if unfinished:
            queue.enqueue('workspace_backfill', 'workspace_backfill', {}, priority=50)
    from .ingestion_history_frontier import dispatch_history_frontiers
    from .ingestion_resource_refresh import repair_source_refreshes
    from .ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
    from .ingestion_work import repair_association_jobs
    from .ingestion_projection import dispatch_workspace_projections
    from .ingestion_fact_refresh import dispatch_fact_refreshes
    from .ingestion_container_refresh import dispatch_container_refreshes
    from .ingestion_html_refresh import dispatch_html_refreshes
    from .ingestion_native_refresh import dispatch_native_requalifications
    from .ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations
    from .ingestion_issuer_refresh import dispatch_issuer_refreshes
    from .ingestion_organizer_refresh import dispatch_organizer_refreshes
    from .ingestion_organizer_acquisition import dispatch_organizer_acquisitions
    from .ingestion_organizer_event_dispatch import dispatch_organizer_events
    from .ingestion_organizer_gazette_refresh import dispatch_gazette_page_rechecks
    from .page_validation_delivery import dispatch_validation_changes
    dispatch_validation_changes(repo)
    from .page_validation_model import dispatch_model_validation_results
    dispatch_model_validation_results(repo)
    from .ingestion_continuity import dispatch_continuity
    dispatch_continuity(repo,set(active) & v2_sources)
    repair_association_jobs(repo, source_ids=set(active) & v2_sources)
    return (enqueued + dispatch_discovery(repo, queue, int(now.timestamp()))
            + dispatch_research(repo, queue, int(now.timestamp())) + dispatch_history_frontiers(repo)
            + repair_source_refreshes(repo, set(active) & v2_sources)
            + dispatch_gazette_repairs(repo, set(active) & v2_sources)
            + dispatch_container_refreshes(repo, set(active) & v2_sources)
            + dispatch_html_refreshes(repo, set(active) & v2_sources)
            + dispatch_hierarchy_invalidations(repo)
            + dispatch_native_requalifications(repo)
            + dispatch_fact_refreshes(repo, set(active) & v2_sources)
            + dispatch_issuer_refreshes(repo, set(active) & v2_sources, selected=active)
            + dispatch_organizer_refreshes(repo, set(active) & v2_sources)
            + dispatch_organizer_acquisitions(repo, set(active) & v2_sources)
            + dispatch_gazette_page_rechecks(repo, set(active) & v2_sources)
            + dispatch_organizer_events(repo, {key: active[key] for key in set(active) & v2_sources},
                {key: max((item['requested_at'] for item in requests if item['source_id'] == key), default=None)
                 for key in set(active) & v2_sources})
            + dispatch_workspace_projections(repo, set(active) & v2_sources))


def dispatch_discovery(repo, queue, now):
    """Keep unresolved geographic research and pending protocol checks on a separate consumer queue."""
    from .source_validation import VALIDATOR_VERSION
    jobs = []
    for target_id in DiscoveryRegistry(repo).due(now):
        target = DiscoveryRegistry(repo).get(target_id)
        kind, key = discovery_job(target_id, target['payload']['kind'])
        previous = queue.get(key)
        if previous and previous['state'] == 'dead':
            policy = SourceRegistry(repo).dataset('discovery_policy.json')
            if now - previous['updated_at'] < policy['failure_retry_seconds']:
                continue
            queue.retry(previous['id'])
        job = queue.enqueue(kind, key, {'target_id': target_id}, priority=10 if kind == 'institution_discovery' else -30)
        if job:
            jobs.append(job)
    with repo.connection() as db:
        version = repo._json_field(db, 'job.payload', 'validator_version')
        sources = [row['source_id'] for row in db.execute(f'''SELECT task.source_id FROM source_validation_tasks task
            JOIN registry_sources source ON source.id=task.source_id
            LEFT JOIN worker_jobs job ON job.job_key='source_validation:' || task.source_id
            WHERE task.next_check_at<=? AND source.authority_status IN ('pending','approved','seeded')
            AND (job.state IS NULL OR job.state<>'dead' OR job.updated_at<=?
                 OR COALESCE(CAST({version} AS INTEGER),0)<>?)
            ORDER BY task.next_check_at,task.source_id LIMIT 20''', (now, now - 86400, VALIDATOR_VERSION))]
    for source_id in sources:
        key = 'source_validation:' + source_id
        payload = {'source_id': source_id, 'validator_version': VALIDATOR_VERSION}
        previous = queue.get(key)
        if previous and previous['state'] == 'dead' and (previous['payload'].get('validator_version') != VALIDATOR_VERSION
                or now - previous['updated_at'] >= 86400):
            queue.retry(previous['id'])
            queue.promote(key, payload)
        job = queue.enqueue('source_validation', key, payload, priority=0)
        if job:
            jobs.append(job)
    return jobs


def main():
    """Run the bare-metal producer independently of leased worker processes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ.get('DATABASE_URL'))
    while True:
        try:
            jobs = dispatch(repo)
        except IngestionContention:
            # Transient evidence contention must not terminate the producer.
            print(json.dumps({'event': 'ingestion_contention', 'retry_in_seconds': None if args.once else 5}), flush=True)
            jobs = []
        if jobs:
            print(json.dumps({'enqueued': len(jobs)}), flush=True)
        if args.once:
            return
        time.sleep(5)


if __name__ == '__main__':
    main()
