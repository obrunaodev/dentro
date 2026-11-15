"""Execute leased PostgreSQL jobs in independently restartable worker containers."""
from .page_validation_ingress import ValidationDependencyUnavailable
import argparse
import json
import os
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.error import HTTPError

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
from .job_queue import Acknowledged, JobQueue, LeaseLost, verify_lease
from .ingestion_routes import RouteChanged
from .ingestion_storage import IngestionContention
from .postgres import open_repository
from .scheduler import _run_source, run_backfill_once, run_history_due, backfill_needs_extension
from .catalog_projection import request_snapshot, project_catalog, publish_catalog, ProjectionSuperseded, enabled
from .extraction_jobs import extract_archive, scan_archives, index_archive, classify_archive
from .publication_jobs import reassess_publication
from .catalog_metrics import refresh_metrics
from .document_pipeline import advance_vision, advance_ocr
from .document_facts import seed_document_facts
from .layout_jobs import advance_layout, validate_layout, check_layout_capacity, LayoutBackpressure
from .document_stages import VisionResponseError, VisionServiceUnavailable, VisionRegionRequired
from .document_links import collect_document_link, scan_document_links, attach_document_link, PublicationLinkRejected
from .fetch_recovery import FetchUnavailable
from .processing_recovery import recover_processing
from .workspace_triage import triage_document
from .workspace_backfill import backfill_workspaces
from runtime.gpu_lock import GPUBusy
from .ingestion_downloads import download_owned_resource
from .ingestion_resource_handoffs import materialize_resource
from .ingestion_extraction import reconcile_pdf
from .ingestion_gazette_cpu import index_edition_cpu
from .ingestion_gazette_repair import vision_gazette_page
from .ingestion_listing import enumerate_listing
from .ingestion_directory_jobs import run_issuer_directory
from .ingestion_candidate_jobs import admit_candidate, merge_candidate_workspaces
from .ingestion_edition_acquisition import materialize_cached_edition
from .ingestion_controlled_process import controlled_receipt_directory
from .ingestion_supervisor import recover_exit_receipts
from .ingestion_inspection import inspect_candidate, inspect_candidate_cpu
from .ingestion_resource_refresh import refresh_source_resources
from .ingestion_container import scan_container
from .ingestion_facts import extract_page_facts
from .ingestion_projection import project_workspace
from .ingestion_organizer_acquisition import acquire_organizer_reader
from .ingestion_http_control import HostBackpressure, ingestion_http_scope
from .ingestion_html_refresh import refresh_html


def _heartbeat(queue, job, stopping, seconds):
    while not stopping.wait(seconds / 3):
        try:
            queue.renew(job, seconds)
        except Exception:
            # Persistence is the authority: a final fenced write rejects an expired or reassigned lease.
            return


def execute_job(repo, job, snapshot_path, collector=collect_configured):
    """Resolve current permissions in the worker process before collecting any queued source."""
    from .page_validation_worker import run_page_validation
    from .ingestion_resource_model import resource_model_page
    handlers = {'ingestion_resource_vision':resource_model_page,'ingestion_validation': run_page_validation, 'processing_recovery': recover_processing, 'catalog_project': project_catalog, 'catalog_metrics': refresh_metrics, 'document_vision': advance_vision,
                'ingestion_fetch': download_owned_resource, 'ingestion_materialize': materialize_resource,
                'ingestion_reconcile': reconcile_pdf, 'ingestion_layout': reconcile_pdf, 'ingestion_ocr': reconcile_pdf,
                'ingestion_gazette': index_edition_cpu, 'ingestion_gazette_vision': vision_gazette_page,
                'ingestion_listing': enumerate_listing, 'ingestion_admission': admit_candidate,
                'ingestion_issuer_directory': run_issuer_directory,
                'ingestion_inspection': inspect_candidate, 'ingestion_inspection_cpu': inspect_candidate_cpu,
                'ingestion_resource_refresh': refresh_source_resources,
                'ingestion_container': scan_container, 'ingestion_html_refresh': refresh_html,
                'ingestion_organizer_acquire': acquire_organizer_reader,
                'ingestion_facts': extract_page_facts,
                'ingestion_project': project_workspace,
                'ingestion_merge': merge_candidate_workspaces,
                'ingestion_edition_ready': materialize_cached_edition,
                'document_triage': triage_document, 'workspace_backfill': backfill_workspaces,
                'contest_extraction': extract_archive, 'contest_resume': extract_archive,
                'contest_download': collect_document_link, 'contest_attach': attach_document_link, 'contest_scan': scan_document_links,
                'document_ocr': advance_ocr, 'catalog_extraction': extract_archive, 'document_facts_seed': seed_document_facts,
                'document_layout': advance_layout, 'layout_validation': validate_layout, 'document_resume': extract_archive,
                'document_links': collect_document_link, 'document_link_attach': attach_document_link, 'semantic_index': index_archive,
                'extraction_scan': scan_archives, 'research': select_research_sources,
                'extraction': extract_archive, 'publication_reassessment': reassess_publication,
                'document_classification': classify_archive, 'document_links_scan': scan_document_links}
    source_handlers = {'source_repair': repair_source, 'source_assessment': assess_source,
                       'source_validation': validate_candidate, 'coverage': check_source, 'discovery': discover_target,
                       'institution_discovery': discover_target, 'official_directory': discover_target}
    if not isinstance(job, dict) or job.get('kind') not in {*handlers, *source_handlers, 'collection', 'history', 'catalog_publish'}:
        raise ValueError('Unsupported worker job')
    if job['kind'] == 'catalog_publish':
        return publish_catalog(repo, job, snapshot_path)
    if job['kind'] in handlers:
        result = handlers[job['kind']](repo, job)
        if not enabled() and result is not None and not isinstance(result,Acknowledged) and (job['kind'] in ('publication_reassessment', 'document_classification')
                or job['kind'] == 'extraction' and result['status'] == 'extracted'
                and os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') != '1'):
            request_snapshot(repo, snapshot_path)
        return result
    if job['kind'] in source_handlers:
        key = 'target_id' if job['kind'] in ('discovery', 'institution_discovery', 'official_directory') else 'source_id'
        return source_handlers[job['kind']](repo, job['payload'][key], job)
    if job['kind'] == 'history':
        if 'opportunity_id' in job['payload']:
            return run_requested_history(repo, job, snapshot_path)
        return run_history_due(repo, snapshot_path, job_lease=job)
    return run_collection_job(repo, job, snapshot_path, collector)


def run_collection_job(repo, job, snapshot_path, collector):
    """Execute one current source subscription without losing its daily or historical checkpoint."""
    source = job['payload']['source_id']
    if source not in {entry['id'] for entry in configured_targets(repo)}:
        return None
    refresh = any(entry['source_id'] == source for entry in repo.pending_collection_refreshes())
    mode = 'daily' if refresh else job['payload']['mode']
    if mode == 'backfill':
        from .observation_operations import resume_source_write
        resumed = resume_source_write(repo, source, 'backfill', job)
        if resumed is not None:
            if not enabled():
                request_snapshot(repo, snapshot_path)
            return resumed
        progress = repo.backfill_progress().get(source)
        if progress is not None and progress['version'] >= 2 and progress['complete'] and not backfill_needs_extension(progress):
            return None
        result = run_backfill_once(repo, source, collector, date.today(), job_lease=job)
    elif mode == 'daily':
        result = _run_source(repo, source, collector, job_lease=job, lookback_days=job['payload'].get('lookback_days', 7),
                             inventory_only=os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1')
    else:
        raise ValueError('Unsupported collection mode')
    if not enabled():
        request_snapshot(repo, snapshot_path)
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
    from .observation_operations import resume_source_write
    resumed = resume_source_write(repo, 'history', 'collection', job,
        suboperation={'focus': focus_id, 'research': research['history_research_key']})
    if resumed is not None:
        if not enabled():
            request_snapshot(repo, snapshot_path)
        return resumed
    previous = next((sweep for sweep in repo.history_sweeps() if sweep['focus_opportunity_id'] == focus_id), None)
    checkpoint = repo.source_checkpoint('history')
    result = collect_history(research, **history_options(repo, research, previous))
    result['history_research_key'] = research['history_research_key']
    repo.record_source_run('history', result, expected_checkpoint=checkpoint, job_lease=job)
    if not enabled():
        request_snapshot(repo, snapshot_path)
    return result


def process_job(repo, queue, job, snapshot_path, collector=collect_configured, lease_seconds=120):
    """Measure queue waiting independently of actual worker execution."""
    if not isinstance(job, dict) or not isinstance(job.get('kind'), str):
        raise ValueError('Invalid timed job')
    started = time.monotonic()
    waiting = max(0, time.time() - job['available_at'])
    outcome = _process_job(repo, queue, job, snapshot_path, collector, lease_seconds)
    print(json.dumps({'event': 'job_timing', 'job_kind': job['kind'], 'outcome': outcome,
        'ready_wait_seconds': round(waiting, 3), 'processing_seconds': round(time.monotonic() - started, 3)}), flush=True)
    return outcome


def _process_job(repo, queue, job, snapshot_path, collector, lease_seconds):
    """Renew ownership during I/O and retain retries when execution fails."""
    stopping = threading.Event()
    heartbeat = threading.Thread(target=_heartbeat, args=(queue, job, stopping, lease_seconds), daemon=True)
    heartbeat.start()
    try:
        with repo.connection() as db:
            verify_lease(db, job)
        if job['kind'] in ('collection', 'history', 'document_links', 'contest_download') and os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1':
            from .storage_pressure import collection_pressure
            pressure = collection_pressure(repo, contest_only=os.environ.get('DENTRO_CONTEST_FIRST') == '1' and job['kind'] != 'document_links')
            if pressure['paused'] and (job['kind'] != 'collection' or pressure['reason'] == 'archive_disk_reserve'):
                queue.defer(job, pressure['reason'])
                return 'deferred'
        if (os.environ.get('DENTRO_STAGED_LAYOUT') == '1'
                and job['kind'] in ('extraction', 'catalog_extraction')):
            check_layout_capacity(repo)
        with ingestion_http_scope(repo, job):
            result = execute_job(repo, job, snapshot_path, collector)
        if isinstance(result, Acknowledged):
            return result.outcome
        if result is None:
            queue.cancel(job)
            return 'cancelled'
        reader_reason = result.get('search_batch', {}).get('blocked') if isinstance(result, dict) else None
        blocked_reader = reader_reason in ('pagination_unproven', 'publisher_date_filter_mismatch')
        failed = isinstance(result, dict) and (result.get('status') == 'failed' or blocked_reader)
        error = ('Reader cannot prove listing coverage: ' + reader_reason if blocked_reader else
                 'Extraction made no readable-page progress' if job['kind'] == 'extraction' else 'Collection failed') if failed else None
        queue.finish(job, error)
        return 'retry' if failed else 'succeeded'
    except ValidationDependencyUnavailable as error:
        try:
            queue.defer(job,str(error),delay=120)
            return 'waiting_validation_dependency'
        except LeaseLost:
            return 'lease_lost'
    except IngestionContention as error:
        try:
            queue.defer(job, str(error), delay=1)
            return 'deferred'
        except LeaseLost:
            return 'lease_lost'
    except RouteChanged as error:
        try:
            if job['kind'] == 'ingestion_fetch':
                from .ingestion_fetch_retarget import retarget_fenced_fetch
                result = retarget_fenced_fetch(repo, job)
                if isinstance(result, Acknowledged):
                    return result.outcome
                if result:
                    return 'retargeted'
            queue.cancel_superseded(job, str(error))
            return 'superseded'
        except LeaseLost:
            return 'lease_lost'
    except LeaseLost:
        return 'lease_lost'
    except HostBackpressure as error:
        try:
            queue.defer(job, str(error), delay=error.delay)
            return 'waiting_publisher'
        except LeaseLost:
            return 'lease_lost'
    except (PublicationLinkRejected, FetchUnavailable) as error:
        try:
            queue.cancel(job, str(error))
            return 'cancelled'
        except LeaseLost:
            return 'lease_lost'
    except VisionServiceUnavailable as error:
        try:
            queue.defer(job, str(error), delay=120)
            return 'deferred'
        except LeaseLost:
            return 'lease_lost'
    except VisionRegionRequired as error:
        try:
            if job['kind'] in ('document_vision', 'ingestion_gazette_vision','ingestion_resource_vision') and error.page is not None:
                parts = job['payload'].get('vision_parts', {})
                if parts.get(str(error.page), 1) < 4 and job['attempts'] < job['max_attempts']:
                    parts = {**parts, str(error.page): parts.get(str(error.page), 1) * 2}
                    with repo.connection() as db:
                        verify_lease(db, job)
                        db.execute('UPDATE worker_jobs SET payload=? WHERE id=?',
                            (json.dumps({**job['payload'], 'vision_parts': parts}), job['id']))
            _fail_job(repo, queue, job, str(error), 'vision_response_retries_exhausted')
            return 'retry'
        except LeaseLost:
            return 'lease_lost'
    except VisionResponseError as error:
        try:
            _fail_job(repo, queue, job, str(error), 'vision_response_retries_exhausted')
            return 'retry'
        except LeaseLost:
            return 'lease_lost'
    except (GPUBusy, ProjectionSuperseded, LayoutBackpressure) as error:
        try:
            queue.defer(job, str(error) if isinstance(error, LayoutBackpressure) else
                        'GPU admission unavailable' if isinstance(error, GPUBusy) else 'Catalog revision changed',
                        delay=1 if isinstance(error, LayoutBackpressure) and job['kind'] == 'document_resume' else 30)
            return 'deferred'
        except LeaseLost:
            return 'lease_lost'
    except HTTPError as error:
        try:
            if job['kind'] == 'document_vision' and error.code == 503:
                queue.defer(job, 'GPU admission unavailable', delay=30)
                return 'deferred'
            _fail_job(repo, queue, job, f'HTTP {error.code}')
            return 'retry'
        except LeaseLost:
            return 'lease_lost'
        finally:
            error.close()
    except Exception as exc:
        # Worker boundaries contain network/database failures; they must leave an observable bounded retry.
        try:
            _fail_job(repo, queue, job, type(exc).__name__ + ': ' + str(exc)[:400])
        except LeaseLost:
            return 'lease_lost'
        return 'retry'
    finally:
        stopping.set()
        heartbeat.join(timeout=2)


def _fail_job(repo, queue, job, reason, evidence_reason='vision_retries_exhausted'):
    if job['kind'] in ('document_layout', 'layout_validation') and job['attempts'] >= job['max_attempts']:
        from .layout_jobs import quarantine_layout_failure
        quarantine_layout_failure(repo, job, reason)
    if job['kind'] == 'document_vision' and job['attempts'] >= job['max_attempts']:
        from .document_pipeline import quarantine_vision_failure
        numbers = job['payload']['pages'] if 'pages' in job['payload'] else [job['payload']['page']]
        for number in numbers:
            page_job = {**job, 'payload': {**job['payload'], 'page': number}}
            quarantine_vision_failure(repo, page_job, reason, evidence_reason)
    queue.finish(job, reason)


def claim_preparation(queue, claims):
    """Drain GPU continuations before admitting more PDFs, then preserve catalog fairness."""
    if type(claims) is not int or claims < 0:
        raise ValueError('Invalid preparation claim count')
    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
        return queue.claim(['contest_extraction', 'contest_resume'], preferred_kind='contest_resume')
    if os.environ.get('DENTRO_STAGED_LAYOUT') == '1':
        try:
            check_layout_capacity(queue.repo)
        except LayoutBackpressure:
            return None
    resumed = queue.claim(['document_resume'])
    if resumed is not None:
        return resumed
    # Pending GPU results must leave the bounded queue before old discovery work
    # can fill it again; ordinary input still shares three catalog turns to one bulk.
    preferred = 'catalog_extraction' if claims % 4 != 3 else None
    return queue.claim(['catalog_extraction', 'extraction', 'extraction_scan'], preferred_kind=preferred)


def claim_download(queue, claims):
    """Give fetches, attachments and link scans turns without claiming blocked downloads."""
    if type(claims) is not int or claims < 0:
        raise ValueError('Invalid download claim count')
    kinds = ['document_links', 'document_link_attach', 'document_links_scan']
    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
        kinds = ['contest_download', 'contest_attach', 'contest_scan', *kinds]
    if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1':
        from .storage_pressure import collection_pressure
        if collection_pressure(queue.repo)['paused']:
            kinds.remove('document_links')
        if 'contest_download' in kinds and collection_pressure(queue.repo, contest_only=True)['paused']:
            kinds.remove('contest_download')
    preferred = kinds[claims % len(kinds)]
    return queue.claim(kinds, preferred_kind=preferred)


def main():
    """Run bounded consumer threads; another process can reclaim jobs after a container interruption."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=('collection', 'coverage', 'discovery', 'inventory', 'validation', 'research', 'agent', 'extraction', 'layout', 'stage-validation', 'ocr', 'publication', 'vision', 'metrics', 'download', 'index', 'catalog', 'catalog-publisher', 'triage', 'workspace', 'ingestion-download', 'ingestion-cpu', 'ingestion-layout', 'ingestion-listing', 'ingestion-admission', 'page-validation'), required=True)
    parser.add_argument('--concurrency', type=int, default=1)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if args.kind in ('agent', 'vision') and os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1':
        parser.error('AI processing is paused by DENTRO_AGENT_ENABLED')
    if not 1 <= args.concurrency <= 8:
        parser.error('Concurrency must be between 1 and 8')
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    repo = open_repository(data, os.environ.get('DATABASE_URL'))
    if args.kind == 'page-validation':
        from .page_validation_worker import require_validator
        with repo.connection() as db:
            require_validator(db)
    queue = JobQueue(repo)
    snapshot = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(data / 'public/catalog.json'))
    kinds = {'page-validation': ['ingestion_validation'], 'collection': ['collection', 'history'], 'download': ['document_links', 'document_links_scan', 'document_link_attach', 'contest_download', 'contest_attach', 'contest_scan'], 'coverage': ['coverage'],
             'ingestion-download': ['ingestion_fetch', 'ingestion_materialize', 'ingestion_edition_ready', 'ingestion_resource_refresh'],
             'ingestion-cpu': ['ingestion_reconcile', 'ingestion_ocr', 'ingestion_gazette', 'ingestion_inspection_cpu', 'ingestion_html_refresh', 'ingestion_facts'], 'ingestion-layout': ['ingestion_layout'],
             'ingestion-listing': ['ingestion_listing'], 'ingestion-admission': ['ingestion_admission', 'ingestion_merge', 'ingestion_inspection', 'ingestion_container', 'ingestion_project', 'ingestion_organizer_acquire'],
             'triage': ['document_triage'], 'workspace': ['workspace_backfill'],
             'discovery': ['discovery'], 'inventory': ['official_directory', 'institution_discovery', 'ingestion_issuer_directory'], 'validation': ['source_validation'], 'agent': ['research', 'source_assessment', 'source_repair'],
             'research': ['research'],
             'extraction': ['document_resume', 'catalog_extraction', 'extraction', 'extraction_scan'],
             'layout': ['document_layout'], 'stage-validation': ['layout_validation', 'processing_recovery'], 'ocr': ['document_ocr'], 'index': ['semantic_index'],
             'publication': ['publication_reassessment', 'document_classification', 'document_facts_seed'],
             'catalog': ['catalog_project'], 'catalog-publisher': ['catalog_publish'], 'vision': ['document_vision', 'ingestion_gazette_vision','ingestion_resource_vision'],
             'metrics': ['catalog_metrics']}[args.kind]
    stopping, running = threading.Event(), set()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    claims, next_recovery = 0, 0
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        while not stopping.is_set():
            running = _harvest(running)
            if args.kind in ('ingestion-cpu', 'ingestion-layout') and time.monotonic() >= next_recovery:
                try:
                    recovery = recover_exit_receipts(repo, controlled_receipt_directory())
                    if recovery['recovered']:
                        print(json.dumps({'cpu_turns_recovered': len(recovery['recovered'])}), flush=True)
                except Exception as error:
                    # A failed database or receipt read must remain visible and be retried.
                    print(json.dumps({'cpu_recovery_error': type(error).__name__}), flush=True)
                next_recovery = time.monotonic() + 30
            while len(running) < args.concurrency:
                job = (claim_preparation(queue, claims) if args.kind == 'extraction' else
                       claim_download(queue, claims) if args.kind == 'download' else
                       queue.claim(kinds, preferred_kind='official_directory' if args.kind == 'inventory' else None))
                claims += 1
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
