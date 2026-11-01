"""Execute leased PostgreSQL jobs in independently restartable worker containers."""
import argparse
import json
import os
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from .collection import configured_targets, collect_configured
from collectors.history import collect_history
from .history_context import history_research, history_options
from .lifecycle import profile_analysis_allowed
from .source_discovery import discover_target
from .research_workflow import select_research_sources
from .source_agent import assess_source
from .source_repair import repair_source
from .source_validation import validate_candidate
from .coverage_worker import check_source
from .job_queue import JobQueue, LeaseLost
from .postgres import open_repository
from .scheduler import _run_source, run_backfill_once, run_history_due, backfill_needs_extension
from .snapshot import export_snapshot
from .extraction_jobs import extract_archive, scan_archives, index_archive
from .publication_jobs import reassess_publication


def _heartbeat(queue, job, stopping, seconds):
    while not stopping.wait(seconds / 3):
        try:
            queue.renew(job, seconds)
        except Exception:
            # Persistence is the authority: a final fenced write rejects an expired or reassigned lease.
            return


def execute_job(repo, job, snapshot_path, collector=collect_configured):
    """Resolve current permissions in the worker process before collecting any queued source."""
    if not isinstance(job, dict) or job.get('kind') not in ('collection', 'history', 'coverage', 'discovery', 'source_validation', 'research', 'source_assessment', 'source_repair', 'extraction', 'extraction_scan', 'semantic_index', 'publication_reassessment'):
        raise ValueError('Unsupported worker job')
    if job['kind'] == 'publication_reassessment':
        result = reassess_publication(repo, job)
        if result is not None:
            export_snapshot(repo, snapshot_path)
        return result
    if job['kind'] == 'semantic_index':
        return index_archive(repo, job)
    if job['kind'] == 'extraction':
        result = extract_archive(repo, job)
        if result is not None and result['status'] == 'extracted':
            export_snapshot(repo, snapshot_path)
        return result
    if job['kind'] == 'extraction_scan':
        return scan_archives(repo, job)
    if job['kind'] == 'source_repair':
        return repair_source(repo, job['payload']['source_id'], job)
    if job['kind'] == 'source_assessment':
        return assess_source(repo, job['payload']['source_id'], job)
    if job['kind'] == 'research':
        return select_research_sources(repo, job)
    if job['kind'] == 'discovery':
        return discover_target(repo, job['payload']['target_id'], job)
    if job['kind'] == 'source_validation':
        return validate_candidate(repo, job['payload']['source_id'], job)
    if job['kind'] == 'coverage':
        return check_source(repo, job['payload']['source_id'], job)
    if job['kind'] == 'history':
        if 'opportunity_id' in job['payload']:
            return run_requested_history(repo, job, snapshot_path)
        return run_history_due(repo, snapshot_path, job_lease=job)
    source = job['payload']['source_id']
    if source not in {entry['id'] for entry in configured_targets(repo)}:
        return None
    refresh = any(entry['source_id'] == source for entry in repo.pending_collection_refreshes())
    mode = 'daily' if refresh else job['payload']['mode']
    if mode == 'backfill':
        progress = repo.backfill_progress().get(source)
        if progress is not None and progress['version'] >= 2 and progress['complete'] and not backfill_needs_extension(progress):
            return None
        result = run_backfill_once(repo, source, collector, date.today(), job_lease=job)
    elif mode == 'daily':
        result = _run_source(repo, source, collector, job_lease=job, lookback_days=job['payload'].get('lookback_days', 7))
    else:
        raise ValueError('Unsupported collection mode')
    export_snapshot(repo, snapshot_path)
    return result


def run_requested_history(repo, job, snapshot_path):
    """Recheck the subscriber's current permissions before a manually requested historical fetch."""
    owner, focus_id = job['payload']['owner_id'], job['payload']['opportunity_id']
    item = repo.opportunity(focus_id)
    if item is None or focus_id not in repo.saved(owner) or not profile_analysis_allowed(item):
        return None
    research = history_research(repo, item, owner)
    if research is None:
        return None
    previous = next((sweep for sweep in repo.history_sweeps() if sweep['focus_opportunity_id'] == focus_id), None)
    checkpoint = repo.source_checkpoint('history')
    result = collect_history(research, **history_options(repo, research, previous))
    result['history_research_key'] = research['history_research_key']
    repo.record_source_run('history', result, expected_checkpoint=checkpoint, job_lease=job)
    export_snapshot(repo, snapshot_path)
    return result


def process_job(repo, queue, job, snapshot_path, collector=collect_configured, lease_seconds=120):
    """Renew ownership during I/O and retain retries when execution fails."""
    stopping = threading.Event()
    heartbeat = threading.Thread(target=_heartbeat, args=(queue, job, stopping, lease_seconds), daemon=True)
    heartbeat.start()
    try:
        result = execute_job(repo, job, snapshot_path, collector)
        if result is None:
            queue.cancel(job)
            return 'cancelled'
        failed = isinstance(result, dict) and result.get('status') == 'failed'
        error = ('Extraction made no readable-page progress' if job['kind'] == 'extraction' else 'Collection failed') if failed else None
        queue.finish(job, error)
        return 'retry' if failed else 'succeeded'
    except LeaseLost:
        return 'lease_lost'
    except Exception as exc:
        # Worker boundaries contain network/database failures; they must leave an observable bounded retry.
        try:
            queue.finish(job, type(exc).__name__)
        except LeaseLost:
            return 'lease_lost'
        return 'retry'
    finally:
        stopping.set()
        heartbeat.join(timeout=2)


def main():
    """Run bounded consumer threads; another process can reclaim jobs after a container interruption."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=('collection', 'coverage', 'discovery', 'validation', 'agent', 'extraction', 'publication'), required=True)
    parser.add_argument('--concurrency', type=int, default=1)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.concurrency <= 8:
        parser.error('Concurrency must be between 1 and 8')
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    repo = open_repository(data, os.environ.get('DATABASE_URL'))
    queue = JobQueue(repo)
    snapshot = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(data / 'public/catalog.json'))
    kinds = {'collection': ['collection', 'history'], 'coverage': ['coverage'],
             'discovery': ['discovery'], 'validation': ['source_validation'], 'agent': ['research', 'source_assessment', 'source_repair'],
             'extraction': ['extraction', 'extraction_scan', 'semantic_index'],
             'publication': ['publication_reassessment']}[args.kind]
    stopping, running = threading.Event(), set()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        while not stopping.is_set():
            running = _harvest(running)
            while len(running) < args.concurrency:
                job = queue.claim(kinds)
                if job is None:
                    break
                running.add(pool.submit(process_job, repo, queue, job, snapshot))
            if args.once:
                for future in running:
                    future.result()
                return
            stopping.wait(1)


def _harvest(running):
    pending = set()
    for future in running:
        if future.done():
            print(json.dumps({'job_outcome': future.result()}), flush=True)
        else:
            pending.add(future)
    return pending


if __name__ == '__main__':
    main()
