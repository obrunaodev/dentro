"""Sample unresolved OCR pixels under the host-wide GPU reservation."""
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
from rebuild.listings.dossier_extraction_page import extract_pdf_page
from rebuild.native.adapter import NativeExtractionError, SECONDS
from rebuild.native.ocr import page_dimensions
from rebuild.native.pixel_vision import _pins
from rebuild.repair.isolated_vision_gateway import qualification_claim, qualification_gateway
from rebuild.repair.vision_gateway import AdmissionPermit, GuardedPixelVisionProvider

_KEEP_ALIVE_SECONDS = 60


class _DossierProvider(GuardedPixelVisionProvider):
    # D03 accepts source PDFs larger than the standalone pixel adapter's limit.
    _max_pdf_bytes = MAX_REVIEWED_PDF_BYTES


def _expand(box, width, height, x, y):
    return (max(0., box[0] - x), max(0., box[1] - y), min(width, box[2] + x), min(height, box[3] + y))


def _prepare(worker, task, evidence, provider):
    checksum, unit, form, size, count, _ = task
    worker.open(checksum, form, size)
    document = worker.document
    if form != 'pdf' or document.page_count != count:
        raise NativeExtractionError('Vision source is not the recorded physical PDF')
    words = []
    current = extract_pdf_page(document, unit, worker.page_images(unit), target_words=words)
    fingerprint = (current.decision, current.method, current.version, current.issue, current.text)
    if current.state != 'vision_pending' or fingerprint != evidence:
        raise NativeExtractionError('Current CPU evidence does not match the unresolved checkpoint')
    if not words:
        raise NativeExtractionError('No eligible low-confidence OCR word on the exact page')
    word = min(words, key=lambda item: (item['confidence'], item['order']))
    width, height = page_dimensions(document, unit, deadline=time.monotonic() + SECONDS)
    target = tuple(word['bbox'])
    context = _expand(target, width, height, 40, 10)
    pixels = provider.prepare(document.path.read_bytes(), unit, target, context)
    if pixels.binding['document_sha256'] != checksum or pixels.binding['page'] != unit:
        raise NativeExtractionError('Rendered pixels do not match the leased page')
    physical = digest(canonical([checksum, unit, pixels.binding['profile_digest'], target, context]))
    intent = {'physical_key': physical, 'intent_id': digest(canonical([physical, current.decision['ocr_candidate_sha256']]))}
    selection = {'scope': 'one_low_confidence_ocr_word', 'eligible_words': len(words),
                 'word_order': word['order'], 'engine_confidence': word['confidence']}
    return intent, pixels, selection


def _review_page(connection, task, prepared, evidence, upstream, pins, deadline):
    intent, pixels, selection = prepared
    candidate = {'method': 'qwen-pixel', 'literal_verified': False, 'selection': selection}
    remaining = min(90., deadline - time.monotonic(), pixels.deadline - time.monotonic())
    if remaining <= 5:
        return store.defer_vision(connection, task, candidate | {'state': 'waiting', 'issue': 'batch_deadline'}, 5), False
    claim = qualification_claim(intent, pixels)
    try:
        with qualification_gateway(('127.0.0.1', 0), upstream, pins, [claim], wall_seconds=remaining,
                                   chat_seconds=remaining, permit_seconds=5,
                                   keep_alive_seconds=_KEEP_ALIVE_SECONDS) as gateway:
            provider = _DossierProvider(gateway.url, pins, admitted=True, keep_alive_seconds=_KEEP_ALIVE_SECONDS)
            permit = provider.admit(intent, task[-1], pixels)
            if not isinstance(permit, AdmissionPermit):
                waiting = candidate | {'state': permit.outcome, 'admission': permit.receipt}
                return store.defer_vision(connection, task, waiting, permit.seconds), False
            charged = candidate | {'state': 'attempt_unknown', 'admission': permit.receipt}
            if not store.charge_vision(connection, task, evidence, charged):
                return 'held', False
            observation = provider.dispatch(pixels, permit)
            snapshot = gateway.snapshot()
            result = charged | {'state': observation['state'], 'observation': observation, 'gateway': snapshot}
            state = store.save_vision(connection, task, result, attempted=True)
            # On disconnect, the upstream may still be processing. The outer
            # context must tear down the runtime before returning shared ownership.
            return state, snapshot['unknown'] or snapshot['active']
    except NativeExtractionError as error:
        failed = candidate | {'state': 'unavailable', 'issue': str(error)[:240]}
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


def run_vision(worker, connection, upstream_context, pins, *, lock_root, scope, limit, seconds, lock_seconds):
    """Keep the shared host lease until the supplied isolated runtime has stopped."""
    _bounded_scope(scope, limit, seconds, lock_root, lock_seconds)
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Vision dispatch requires a separate autocommit database connection')
    preparation = _DossierProvider('http://127.0.0.1:1', _pins(pins), keep_alive_seconds=_KEEP_ALIVE_SECONDS)
    deadline, counts, upstream = time.monotonic() + seconds, {}, None
    with store.slot(connection, vision=True) as acquired, ExitStack() as runtime:
        if not acquired:
            return {'held': 1}
        store.expire(connection, vision=True, scope=scope)
        for _ in range(limit):
            if time.monotonic() >= deadline or not (task := store.claim_unit(
                    connection, vision=True, preferred=worker.checksum, scope=scope)):
                break
            evidence = store.vision_cpu_evidence(connection, task)
            if evidence is None:
                state, stop = 'held', False
            else:
                try:
                    prepared = _prepare(worker, task, evidence, preparation)
                except (OSError, StorageError, ValueError) as error:
                    state = store.save_vision(connection, task, {'state': 'unavailable', 'issue': str(error)[:240],
                                                               'literal_verified': False}, attempted=False)
                    stop = False
                else:
                    if upstream is None:
                        try:
                            runtime.enter_context(gpu_lease(lock_root, timeout=lock_seconds))
                        except GPUBusy:
                            state = store.defer_vision(connection, task, {'state': 'waiting',
                                                       'issue': 'shared_gpu_busy', 'trusted_no_start': True}, 30)
                            counts[state] = counts.get(state, 0) + 1
                            break
                        upstream = runtime.enter_context(upstream_context)
                    state, stop = _review_page(connection, task, prepared, evidence, upstream, pins, deadline)
            counts[state] = counts.get(state, 0) + 1
            if stop:
                break
    return counts
