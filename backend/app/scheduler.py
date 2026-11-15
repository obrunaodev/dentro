"""Run bounded official-source checks daily and export a local public snapshot."""
import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from collectors.history import collect_history
from .collection import configured_targets, collect_configured
from .lifecycle import profile_analysis_allowed
from .postgres import open_repository
from .repository import Repository
from .catalog_projection import request_snapshot, catalog_items
from .catalog_window import catalog_window
from .history_context import history_research, history_options


# Each parent can expand into eight PDFs; small batches expose checkpoints before moving to another source.
BATCH_DOCUMENTS = 3
BATCH_SEARCH_PAGES = 2
WORKERS = 4


def _collect_batch(repo, source_id, collector, checkpoint, search_cursor=None, completion_since=None, force_refresh=False, lookback_days=7, inventory_only=False):
    epoch = datetime.now(timezone.utc).date().isoformat() if completion_since is None else completion_since
    return collector(source_id, document_offset=checkpoint['offset'],
                     search_cursor=checkpoint['search_cursor'] if search_cursor is None else search_cursor,
                     document_limit=0 if inventory_only else BATCH_DOCUMENTS, page_limit=BATCH_SEARCH_PAGES,
                     document_retry_after=repo.document_retry_after(source_id),
                     linked_document_offsets=repo.linked_document_offsets(source_id, since=epoch),
                     discovery_cursors=repo.discovery_cursors(source_id),
                     pending_observations=[] if inventory_only else repo.pending_observations(source_id), force_refresh=force_refresh, lookback_days=lookback_days,
                     **({'inventory_only': True} if inventory_only else {}),
                     **({'followed_urls': repo.followed_publication_urls(source_id)} if collector is collect_configured else {}))


def _run_source(repo, source_id, collector, job_lease=None, lookback_days=7, inventory_only=False):
    from .observation_operations import resume_source_write
    resumed = resume_source_write(repo, source_id, 'collection', job_lease)
    if resumed is not None:
        return resumed
    requests = [item for item in repo.pending_collection_refreshes() if item['source_id'] == source_id]
    checkpoint = repo.source_checkpoint(source_id)
    result = _collect_batch(repo, source_id, collector, checkpoint, force_refresh=bool(requests),
                            lookback_days=lookback_days, inventory_only=inventory_only)
    repo.record_source_run(source_id, result, expected_checkpoint=checkpoint, job_lease=job_lease)
    if requests and result['status'] != 'failed':
        repo.complete_collection_refresh(source_id, max(item['requested_at'] for item in requests))
    return result


def run_once(repo: Repository, snapshot_path: str, collector=collect_configured, source_ids=None) -> list[dict]:
    """Check each configured source once, retaining failures and review-only observations."""
    active = [item['id'] for item in configured_targets(repo)]
    selected = active if source_ids is None else [source for source in source_ids if source in active]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_run_source, repo, source, collector) for source in selected]
        results = [future.result() for future in futures]
    request_snapshot(repo, snapshot_path)
    return results


def _checked_time(result):
    checked = datetime.fromisoformat(result['checked_at'].replace('Z', '+00:00'))
    return checked.replace(tzinfo=timezone.utc) if checked.tzinfo is None else checked


def _retained_backoff(result):
    batch = result.get('retained_pending_batch')
    if (batch is None or not batch.get('normal_sweep_complete') or not batch.get('all_deferred')
            or batch.get('next_retry_at') is None):
        return None
    return datetime.fromisoformat(batch['next_retry_at'])


def next_check_at(result: dict) -> datetime:
    """Resume unfinished sweeps promptly, while completed listing checks remain daily."""
    checked = _checked_time(result)
    if result['status'] == 'failed':
        return checked + timedelta(hours=1)
    if result.get('metadata_only'):
        listing_done = (result.get('search_batch', {}).get('listing_complete') is True
                        and result['search_batch'].get('next_cursor') is None)
        return checked + (timedelta(days=1) if listing_done else timedelta(seconds=60))
    deferred_until = _retained_backoff(result)
    if deferred_until is not None:
        return max(deferred_until, checked + timedelta(seconds=60))
    pending = (result.get('sweep_complete') is False
               or any(item.get('document_errors') or item.get('document_deferred') for item in result.get('observations', []))
               or result.get('document_batch', {}).get('next_offset', 0) != 0
               or result.get('search_batch', {}).get('next_cursor') is not None
               or result['status'] == 'partial' and 'document_batch' not in result and 'sweep_complete' not in result)
    return checked + (timedelta(seconds=60) if pending else timedelta(days=1))


def due_sources(repo: Repository, now=None) -> list[str]:
    """Choose sources with unfinished, failed, stale, or due retry work."""
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError('Scheduler time must include a timezone')
    latest = {item['source_id']: item for item in repo.source_status()}
    due = []
    active = {item['id'] for item in configured_targets(repo)}
    requested = {item['source_id'] for item in repo.pending_collection_refreshes()}
    for source in sorted(active):
        if source in requested:
            due.append(source)
            continue
        if source not in latest:
            due.append(source)
            continue
        status = latest[source]
        scheduled = next_check_at(status['last_attempt'])
        deferred = (set(status['last_attempt']['retained_pending_batch']['deferred_parent_urls'])
                    if _retained_backoff(status['last_attempt']) is not None else set())
        pending = set(repo.discovery_cursors(source)) | {
            parent for parent, offset in repo.linked_document_offsets(source).items() if offset != 0}
        if pending - deferred:
            scheduled = min(scheduled, _checked_time(status['last_attempt']) + timedelta(seconds=60))
        retries = status.get('document_retries', [])
        if retries:
            retry_at = min(datetime.fromisoformat(item['next_retry_at']) for item in retries)
            # One bounded batch each minute suffices when a due document is later in the inventory.
            scheduled = min(scheduled, max(retry_at, _checked_time(status['last_attempt']) + timedelta(seconds=60)))
        if scheduled <= now:
            due.append(source)
    return sorted(due, key=lambda source: latest.get(source, {}).get('last_attempt', {}).get('checked_at', ''))


def run_due(repo: Repository, snapshot_path: str, collector=collect_configured, now=None) -> list[dict]:
    """Check due sources without re-fetching completed sources during other sweeps."""
    return run_once(repo, snapshot_path, collector, source_ids=due_sources(repo, now))


def initial_backfill(source: str, as_of: date) -> dict:
    """Partition the catalog window into resumable searches for a configured protocol."""
    if not isinstance(source, str) or not source or len(source) > 200 or not isinstance(as_of, date):
        raise ValueError('Invalid backfill request')
    end = as_of - timedelta(days=8)
    start = date.fromisoformat(catalog_window(as_of)['from_date'])
    window_start = max(start, end - timedelta(days=6))
    return {'version': 2, 'source': source, 'anchor_date': as_of.isoformat(),
            'from_date': start.isoformat(), 'to_date': end.isoformat(),
            'window_start': window_start.isoformat(), 'window_end': end.isoformat(),
            'windows_completed': 0, 'windows_total': ((end - start).days + 7) // 7,
            'complete': False, 'collector_cursor': {'source': source, 'start_date': window_start.isoformat(),
                                                   'end_date': end.isoformat(), 'page': 1}}


def _backfill_result(state, result):
    updated = {**state, 'last_checked_at': result['checked_at'], 'last_status': result['status']}
    if result['status'] == 'failed':
        return updated
    search = result.get('search_batch', {})
    offset = result.get('document_batch', {}).get('next_offset', 0)
    cursor = search.get('next_cursor')
    # Child queues drain through the regular source worker; a delayed banca must not block older journal windows.
    searched = search.get('listing_complete', result.get('sweep_complete') is True) and cursor is None and offset == 0
    if not searched:
        updated['collector_cursor'] = cursor if cursor is not None else state['collector_cursor']
        return updated
    updated['windows_completed'] += 1
    previous_end = date.fromisoformat(state['window_start']) - timedelta(days=1)
    earliest = date.fromisoformat(state['from_date'])
    if previous_end < earliest:
        updated.update(complete=True, collector_cursor=None)
        return updated
    previous_start = max(earliest, previous_end - timedelta(days=6))
    updated.update(window_start=previous_start.isoformat(), window_end=previous_end.isoformat(),
                   collector_cursor={'source': state['source'], 'start_date': previous_start.isoformat(),
                                     'end_date': previous_end.isoformat(), 'page': 1})
    return updated


def backfill_needs_extension(state):
    """Detect a saved historical range that is shorter than the current catalog policy."""
    if not isinstance(state, dict):
        raise ValueError('Invalid historical state')
    cutoff = catalog_window(date.fromisoformat(state['anchor_date']))['from_date']
    return state['from_date'] > cutoff


def _extend_backfill(state):
    if not backfill_needs_extension(state):
        return state
    start = date.fromisoformat(catalog_window(date.fromisoformat(state['anchor_date']))['from_date'])
    updated = {**state, 'from_date': start.isoformat()}
    if state['complete']:
        end = date.fromisoformat(state['from_date']) - timedelta(days=1)
        window_start = max(start, end - timedelta(days=6)).isoformat()
        updated.update(complete=False, window_start=window_start, window_end=end.isoformat(),
                       collector_cursor={'source': state['source'], 'start_date': window_start,
                                         'end_date': end.isoformat(), 'page': 1})
    # Preserve the current weekly boundary and count its older continuation exactly.
    remaining = (date.fromisoformat(updated['window_start']) - start).days
    updated['windows_total'] = state['windows_completed'] + 1 + (remaining + 6) // 7
    return updated


def run_backfill_once(repo: Repository, source: str, collector=collect_configured, as_of=None, job_lease=None) -> dict:
    """Persist one bounded historical batch without advancing the daily journal checkpoint."""
    from .observation_operations import resume_source_write
    resumed = resume_source_write(repo, source, 'backfill', job_lease)
    if resumed is not None:
        return resumed
    checkpoint_key = 'backfill:' + source
    checkpoint = repo.source_checkpoint(checkpoint_key)
    state = checkpoint['search_cursor']
    if state is None or state['version'] < 2:
        state = initial_backfill(source, date.today() if as_of is None else as_of)
    else:
        state = _extend_backfill(state)
    if state['complete']:
        raise ValueError('Backfill already complete')
    result = _collect_batch(repo, source, collector, checkpoint, search_cursor=state['collector_cursor'],
                            completion_since=state['anchor_date'], inventory_only=True)
    result = {**result, 'collection_mode': 'backfill', 'backfill_state': _backfill_result(state, result)}
    repo.record_source_run(source, result, expected_checkpoint=checkpoint, checkpoint_source_id=checkpoint_key, job_lease=job_lease)
    return result


def _backfill_due(state, now):
    if state is None or state['version'] < 2 or backfill_needs_extension(state):
        return True
    if state['complete']:
        return False
    checked = _checked_time({'checked_at': state['last_checked_at']})
    return checked + (timedelta(hours=1) if state['last_status'] == 'failed' else timedelta(seconds=60)) <= now


class CollectionWorker:
    """Keep independent source jobs moving while slow hosts occupy only one worker slot."""
    def __init__(self, repo, snapshot_path, collector=collect_configured, workers=WORKERS):
        self.repo, self.snapshot_path, self.collector = repo, snapshot_path, collector
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.workers, self.running, self.last_mode = workers, {}, {}
        self.history_checked = datetime.min.replace(tzinfo=timezone.utc)

    def tick(self, now=None):
        """Harvest completed jobs and fairly dispatch bounded daily or bootstrap work."""
        now = datetime.now(timezone.utc) if now is None else now
        completed = self._harvest()
        if (now - self.history_checked >= timedelta(seconds=60) and 'history' not in self.running
                and len(self.running) < self.workers):
            self.running['history'] = self.pool.submit(run_history_due, self.repo, self.snapshot_path, now=now)
            self.history_checked = now
        due = due_sources(self.repo, now)
        definitions = configured_targets(self.repo)
        historical_sources = {item['id'] for item in definitions if item['config'].get('backfill') is True}
        backfills = self.repo.backfill_progress()
        candidates = due + [source for source in sorted(historical_sources)
                            if source not in due and _backfill_due(backfills.get(source), now)]
        requested = {item['source_id'] for item in self.repo.pending_collection_refreshes()}
        for source in candidates:
            if len(self.running) == self.workers:
                break
            if source in self.running:
                continue
            historical = source not in requested and source in historical_sources and _backfill_due(backfills.get(source), now)
            mode = 'backfill' if historical and (source not in due or self.last_mode.get(source) == 'daily') else 'daily'
            task = run_backfill_once if mode == 'backfill' else _run_source
            arguments = (self.repo, source, self.collector, now.date()) if mode == 'backfill' else (self.repo, source, self.collector)
            self.running[source] = self.pool.submit(task, *arguments)
            self.last_mode[source] = mode
        return completed

    def _harvest(self):
        completed = []
        for source, future in list(self.running.items()):
            if not future.done():
                continue
            del self.running[source]
            try:
                result = future.result()
                completed.extend(result if source == 'history' else [result])
            except Exception as error:
                # A collector/persistence I/O failure must not stop unrelated official sources.
                result = {'source': source, 'status': 'failed', 'checked_at': datetime.now(timezone.utc).isoformat(),
                          'error': str(error), 'observations': []}
                self.repo.record_source_run(source, result)
                completed.append(result)
        if completed:
            request_snapshot(self.repo, self.snapshot_path)
        return completed

    def close(self):
        """Finish dispatched jobs before releasing worker threads."""
        self.pool.shutdown(wait=True)


def run_history_due(repo: Repository, snapshot_path: str, collector=collect_history, now=None, job_lease=None) -> list[dict]:
    """Continue each requested exam archive until its bounded traversal finishes."""
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError('Scheduler time must include a timezone')
    opportunities = {item['id']: item for item in catalog_items(repo)}
    results = []
    for sweep in repo.history_sweeps():
        focus = opportunities.get(sweep['focus_opportunity_id'])
        if focus is None or not repo.has_subscribers(focus['id']) or not profile_analysis_allowed(focus, now):
            continue
        research = history_research(repo, focus)
        if research is None:
            continue
        from .observation_operations import resume_source_write
        resumed = resume_source_write(repo, 'history', 'collection', job_lease,
            suboperation={'focus': focus['id'], 'research': research['history_research_key']})
        if resumed is not None:
            results.append(resumed)
            continue
        same_research = research['history_research_key'] == sweep.get('history_research_key')
        complete = sweep.get('sweep_complete') is True
        retries = sweep['document_retries']
        if same_research and complete and not retries:
            continue
        scheduled = next_check_at(sweep) if same_research else now
        if retries:
            scheduled = min(scheduled, max(min(datetime.fromisoformat(item['next_retry_at']) for item in retries),
                                           _checked_time(sweep) + timedelta(seconds=60)))
        if scheduled > now:
            continue
        checkpoint = repo.source_checkpoint('history')
        as_of = date.fromisoformat(sweep['requested_as_of']) if sweep.get('requested_as_of') else _checked_time(sweep).date()
        result = collector(research, as_of=as_of, **history_options(repo, research, sweep))
        result['history_research_key'] = research['history_research_key']
        repo.record_source_run('history', result, expected_checkpoint=checkpoint, job_lease=job_lease)
        results.append(result)
    if results:
        request_snapshot(repo, snapshot_path)
    return results


def main() -> None:
    """Run once for cron or continuously on a 24-hour interval."""
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true', help='Run once and exit')
    args = parser.parse_args()
    data_dir = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    repo = open_repository(data_dir, os.environ.get('DATABASE_URL'))
    snapshot = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(data_dir / 'public' / 'catalog.json'))
    if args.once:
        results = run_once(repo, snapshot)
        print(' '.join(f"{result['source']}={result['status']}" for result in results), flush=True)
        return
    worker = CollectionWorker(repo, snapshot)
    try:
        while True:
            now = datetime.now(timezone.utc)
            results = worker.tick(now)
            if results:
                print(' '.join(f"{result['source']}={result['status']}" for result in results), flush=True)
            time.sleep(5)
    finally:
        worker.close()


if __name__ == '__main__':
    main()
