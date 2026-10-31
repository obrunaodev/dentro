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


def dispatch(repo, now=None):
    """Deduplicate due collection, historical, and nationwide verification jobs in persistent storage."""
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError('Dispatcher time must include a timezone')
    queue = JobQueue(repo, clock=lambda: now.timestamp())
    active = {entry['id']: entry for entry in configured_targets(repo)}
    due = set(due_sources(repo, now))
    requests = repo.pending_collection_refreshes()
    requested = {entry['source_id'] for entry in requests}
    backfills = repo.backfill_progress()
    enqueued = []
    for source_id, definition in active.items():
        historical = definition['config'].get('backfill') is True and _backfill_due(backfills.get(source_id), now)
        if source_id not in due and not historical:
            continue
        previous = queue.get('collection:' + source_id)
        mode = ('backfill' if historical and source_id not in requested and
                (source_id not in due or previous is not None and previous['payload']['mode'] == 'daily') else 'daily')
        refresh = max((entry['requested_at'] for entry in requests if entry['source_id'] == source_id), default=None)
        payload = {'source_id': source_id, 'mode': mode, 'refresh_requested_at': refresh}
        if source_id in requested and previous and 'lookback_days' in previous['payload']:
            payload['lookback_days'] = previous['payload']['lookback_days']
        if previous and previous['state'] == 'dead' and refresh and refresh != previous['payload'].get('refresh_requested_at'):
            queue.retry(previous['id'])
        job = queue.enqueue('collection', 'collection:' + source_id, payload,
                            priority=100 if source_id in requested else 20 if mode == 'daily' else 0)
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
    return enqueued


def main():
    """Run the bare-metal producer independently of leased worker processes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ.get('DATABASE_URL'))
    while True:
        jobs = dispatch(repo)
        if jobs:
            print(json.dumps({'enqueued': len(jobs)}), flush=True)
        if args.once:
            return
        time.sleep(5)


if __name__ == '__main__':
    main()
