"""Validate unread OCR regions, reserving the shared GPU only for remaining gaps."""
from contextlib import ExitStack
import math
import re
import time

from psycopg.pq import TransactionStatus

from backend.runtime.gpu_lock import GPUBusy, gpu_lease
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.evidence.storage import StorageError
from rebuild.institutions.source import canonical, digest
from rebuild.listings import dossier_extraction_store as store
from rebuild.listings.dossier_extraction_regions import (
    audit_table_cells, complete_text, focused_literal, inspect_region, page_regions, validate_region,
)
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.pixel_vision import _pins
from rebuild.repair.isolated_vision_gateway import qualification_claim, qualification_gateway
from rebuild.repair.vision_gateway import AdmissionPermit, GuardedPixelVisionProvider

_KEEP_ALIVE_SECONDS = 60


class _DossierProvider(GuardedPixelVisionProvider):
    # D03 accepts source PDFs larger than the standalone pixel adapter's limit.
    _max_pdf_bytes = MAX_REVIEWED_PDF_BYTES


def _expand(box, width, height, x, y):
    return (max(0., box[0] - x), max(0., box[1] - y), min(width, box[2] + x), min(height, box[3] + y))


def _pixels(worker, task, evidence, provider, word, dimensions):
    checksum, unit = task[:2]
    target = tuple(word['bbox'])
    context = _expand(target, *dimensions, 40, 10)
    pixels = provider.prepare(worker.document.path.read_bytes(), unit, target, context)
    if pixels.binding['document_sha256'] != checksum or pixels.binding['page'] != unit:
        raise NativeExtractionError('Rendered pixels do not match the leased page')
    physical = digest(canonical([checksum, unit, pixels.binding['profile_digest'], target, context]))
    intent = {'physical_key': physical, 'intent_id': digest(canonical([physical, evidence[0]['ocr_candidate_sha256']]))}
    return intent, pixels


def _progress(previous, evidence, regions):
    anchor = {'policy_revision': 3, 'method': 'qwen-pixel', 'source_ocr_sha256': evidence[0]['ocr_candidate_sha256'],
              'region_count': len(regions['unread'])}
    if previous and previous.get('policy_revision') in (2, 3):
        if any(previous.get(key) != anchor[key] for key in ('method', 'source_ocr_sha256', 'region_count')):
            raise NativeExtractionError('Saved region plan differs from the current CPU evidence')
        results = previous['regions']
        if [item['order'] for item in results] != [word['order'] for word in regions['unread'][:len(results)]]:
            raise NativeExtractionError('Saved regions are not a prefix of the exact region plan')
        return previous | {'policy_revision': 3}
    progress = anchor | {'regions': [], 'literal_verified': False}
    if previous and 'legacy_sample' in previous:
        progress['legacy_sample'] = previous['legacy_sample']
    if previous and 'prior_region_run' in previous:
        progress['prior_region_run'] = previous['prior_region_run']
    return progress


def _checkpoint(progress, receipt=None):
    if receipt is None:
        return progress
    return {key: value for key, value in progress.items() if key not in ('issue', 'admission', 'trusted_no_start')} | {
        'regions': [*progress['regions'], receipt]}


def _persist(connection, task, progress, regions, evidence, *, attempted):
    complete = len(progress['regions']) == progress['region_count']
    text = complete_text(regions, progress['regions'], evidence[4]) if complete else None
    result = progress | {'state': 'validated' if text else 'unresolved' if complete else 'pending',
                         'all_unread_regions_validated': text is not None}
    state = store.save_vision(connection, task, result, attempted=attempted, complete=complete, text=text,
                              evidence=evidence)
    return state


def _observation(raw, binding):
    fields = ('request_id', 'raw_response_sha256', 'transcript', 'state')
    observation = {key: raw[key] for key in fields}
    observation['issues'] = [item['code'] for item in raw['issues']]
    if any(raw.get(key) != value for key, value in binding.items()):
        raise NativeExtractionError('Qwen observation differs from the exact rendered crop')
    return binding | observation


def _review_region(connection, task, prepared, evidence, upstream, pins, deadline, *, progress, receipt, regions, word):
    intent, pixels = prepared
    remaining = min(90., deadline - time.monotonic(), pixels.deadline - time.monotonic())
    if remaining <= 5:
        wait = progress | {'state': 'waiting', 'issue': 'batch_deadline'}
        return store.defer_vision(connection, task, wait, 5), False
    claim = qualification_claim(intent, pixels)
    charged = False
    try:
        with qualification_gateway(('127.0.0.1', 0), upstream, pins, [claim], wall_seconds=remaining,
                                   chat_seconds=remaining, permit_seconds=5,
                                   keep_alive_seconds=_KEEP_ALIVE_SECONDS) as gateway:
            provider = _DossierProvider(gateway.url, pins, admitted=True, keep_alive_seconds=_KEEP_ALIVE_SECONDS)
            permit = provider.admit(intent, task[-1], pixels)
            if not isinstance(permit, AdmissionPermit):
                wait = progress | {'state': permit.outcome, 'admission': permit.receipt}
                return store.defer_vision(connection, task, wait, permit.seconds), False
            receipt |= {'request': pixels.binding, 'admission': permit.receipt,
                        'validation': {'state': 'unresolved', 'issue': 'attempt_unknown'}}
            charged = store.charge_vision(connection, task, evidence, _checkpoint(progress, receipt))
            if not charged:
                return 'held', False
            observation = _observation(provider.dispatch(pixels, permit), pixels.binding)
            snapshot = gateway.snapshot()
            ambiguous = snapshot['unknown'] or snapshot['active']
            validation = {'state': 'unresolved', 'issue': 'gateway_dispatch_not_confirmed'}
            if not ambiguous and snapshot['started'] == snapshot['completed'] == 1:
                validation = validate_region(word, receipt['focused_cpu'], observation)
            receipt |= {'observation': observation, 'gateway': snapshot, 'validation': validation}
            return _persist(connection, task, _checkpoint(progress, receipt), regions, evidence, attempted=True), ambiguous
    except NativeExtractionError as error:
        if charged:
            receipt['validation']['issue'] = str(error)[:240]
            state = _persist(connection, task, _checkpoint(progress, receipt), regions, evidence, attempted=True)
            return state, True
        failed = progress | {'state': 'unavailable', 'issue': str(error)[:240]}
        return store.defer_vision(connection, task, failed, 30), True


def _bounded_scope(scope, limit, seconds, lock_root, lock_seconds):
    if (type(scope) not in (tuple, list) or not 1 <= len(scope) <= 100
            or any(type(page) not in (tuple, list) or len(page) != 2
                   or type(page[0]) is not str or not re.fullmatch('[a-f0-9]{64}', page[0])
                   or type(page[1]) is not int or not 1 <= page[1] <= 2000 for page in scope)
            or type(limit) is not int or not 1 <= limit <= 100
            or type(seconds) is not int or not 1 <= seconds <= 900
            or not isinstance(lock_root, str) or not lock_root.startswith('/')
            or type(lock_seconds) not in (int, float) or not math.isfinite(lock_seconds)
            or not 0 < lock_seconds <= min(seconds, 15)):
        raise ValueError('Bounded exact source/page scope and shared GPU reservation required')


def _next_region(worker, task, evidence, previous, region_cache):
    key = task[:2], evidence
    if region_cache[0] != key:
        region_cache[:] = key, page_regions(worker, task, evidence)
    regions = region_cache[1]
    progress = _progress(previous, evidence, regions)
    if len(progress['regions']) == progress['region_count']:
        return regions, progress, None, None
    word = regions['unread'][len(progress['regions'])]
    receipt = inspect_region(worker.document, task[1], regions, word, recognize=focused_literal)
    return regions, progress, word, receipt


def _work_region(worker, connection, task, preparation, upstream_context, pins, deadline, region_cache):
    evidence = store.vision_cpu_evidence(connection, task)
    if evidence is None:
        return 'held', False
    previous = store.vision_progress(connection, task)
    if previous and previous.get('policy_revision') in (4, 5, 6, 7, 8, 9):
        return _work_cells(worker, connection, task, evidence, previous, deadline), False
    try:
        regions, progress, word, receipt = _next_region(worker, task, evidence, previous, region_cache)
    except (OSError, StorageError, ValueError) as error:
        result = (previous or {}) | {'state': 'unavailable', 'issue': str(error)[:240], 'literal_verified': False}
        return store.save_vision(connection, task, result, attempted=False, evidence=evidence), False
    if (word is None or receipt['validation']['state'] == 'validated' or 'table_rows' in receipt
            or 'prior_region_run' in progress):
        return _persist(connection, task, _checkpoint(progress, receipt), regions, evidence, attempted=False), False
    try:
        prepared = _pixels(worker, task, evidence, preparation, word, regions['dimensions'])
    except (OSError, ValueError) as error:
        receipt['validation']['issue'] = str(error)[:240]
        return _persist(connection, task, _checkpoint(progress, receipt), regions, evidence, attempted=False), False
    try:
        upstream = upstream_context()
    except GPUBusy:
        wait = progress | {'state': 'waiting', 'issue': 'shared_gpu_busy', 'trusted_no_start': True}
        return store.defer_vision(connection, task, wait, 30), True
    return _review_region(connection, task, prepared, evidence, upstream, pins, deadline,
                          progress=progress, receipt=receipt, regions=regions, word=word)


def _work_cells(worker, connection, task, evidence, previous, deadline):
    try:
        result, text = audit_table_cells(worker, task, evidence, previous, deadline=deadline)
    except (OSError, StorageError, ValueError) as error:
        result = previous | {'state': 'unavailable', 'issue': str(error)[:240], 'literal_verified': False}
        text = None
    return store.save_vision(connection, task, result, attempted=False, text=text, evidence=evidence, previous=previous)


def run_vision(worker, connection, upstream_context, pins, *, lock_root, scope, limit, seconds, lock_seconds):
    """Process bounded regions and keep any acquired GPU lease through runtime teardown."""
    _bounded_scope(scope, limit, seconds, lock_root, lock_seconds)
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Vision dispatch requires a separate autocommit database connection')
    preparation = _DossierProvider('http://127.0.0.1:1', _pins(pins), keep_alive_seconds=_KEEP_ALIVE_SECONDS)
    deadline, counts, upstream, region_cache = time.monotonic() + seconds, {}, None, [None, None]
    with store.slot(connection, vision=True) as acquired, ExitStack() as runtime:
        if not acquired:
            return {'held': 1}
        store.expire(connection, vision=True, scope=scope)

        def get_upstream():
            nonlocal upstream
            if upstream is None:
                runtime.enter_context(gpu_lease(lock_root, timeout=lock_seconds))
                upstream = runtime.enter_context(upstream_context)
            return upstream

        for _ in range(limit):
            if time.monotonic() >= deadline or not (task := store.claim_unit(
                    connection, vision=True, preferred=worker.checksum, scope=scope)):
                break
            state, stop = _work_region(worker, connection, task, preparation, get_upstream, pins, deadline,
                                       region_cache)
            if state == 'unresolved' and store.resume_table_cells(connection, [task[:2]], clipped_only=True):
                state = 'vision_pending'
                if upstream is not None:
                    stop = True
            counts[state] = counts.get(state, 0) + 1
            if stop:
                break
    return counts
