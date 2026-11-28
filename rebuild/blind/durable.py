"""Persist bounded handoff traversal on the existing route-bound listing cursor."""
from collections import deque
from contextlib import ExitStack
from datetime import datetime, timezone
import http.client
import math
import re
import time

from psycopg.types.json import Jsonb
from rebuild.blind.handoff import DEFAULT_LIMITS, _initial_state, _validate_inputs, _visit, notice_urls
from rebuild.blind.handoff_pdf_limits import reserve_task
from rebuild.blind.handoff_transport import MAX_HTTP_HOPS, scoped_fetcher
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, PdfSpool, ResponseLimit, replay_spool
from rebuild.evidence.storage import PublicStorage, StorageError
from rebuild.evidence.store import record_body
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage, open_scan, route_fence


def validate_configuration(inputs):
    """Validate one retained notice and the source scopes used for its traversal."""
    if not isinstance(inputs, dict) or 'handoff' not in inputs:
        raise ValueError('Handoff inputs required')
    configuration = inputs['handoff']
    if not isinstance(configuration, dict) or set(configuration) != {'notice', 'policy', 'window'}:
        raise ValueError('Exact retained-notice handoff configuration required')
    if not isinstance(configuration['window'], list) or len(configuration['window']) != 2:
        raise ValueError('Two canonical inclusive handoff dates required')
    _validate_inputs(configuration['notice'], configuration['policy'], tuple(configuration['window']),
                     DEFAULT_LIMITS, scoped_fetcher(configuration['policy']))
    roots = [link['url'] for link in notice_urls(configuration['notice']['text']) if not link['error']]
    if not roots or inputs['pages'] != list(dict.fromkeys(roots)) or 'observation' in inputs:
        raise ValueError('Handoff pages must equal notice-derived roots')
    state = _initial_state(configuration['notice'], configuration['policy'], tuple(configuration['window']),
                           DEFAULT_LIMITS, scoped_fetcher(configuration['policy']), False)
    if not state['queue']:
        raise ValueError('At least one source-authorized notice root required')


def _json(value):
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (set, tuple, deque, list)):
        return [_json(item) for item in (sorted(value) if isinstance(value, set) else value)]
    return value


def _frontier(state):
    return _json({key: state[key] for key in ('queue', 'queued', 'terms', 'edges', 'gaps', 'deferred')})


def _restore(value, state):
    state.update(value, queue=deque(value['queue']), queued=set(value['queued']))
    state['deferred'] = value.get('deferred', [])
    for terms in [state['terms']] + [task['terms'] for task in state['queue'] if 'terms' in task]:
        terms.update({key: set(items) for key, items in terms.items()})
    for task in state['queue']:
        task['event_urls'] = tuple(task['event_urls'])


def _open(connection, source, listing, inputs, generation):
    if generation is None:
        raise StalePage('Durable handoff requires an enrolled route generation')
    scan = open_scan(connection, source, listing, inputs, route_generation=generation)
    config = inputs['handoff']
    state = _initial_state(config['notice'], config['policy'], tuple(config['window']),
                           dict(DEFAULT_LIMITS), scoped_fetcher(config['policy']), False)
    state['queued'] = {digest(canonical(key)) for key in state['queued']}
    state['deferred'] = []
    with connection.transaction():
        route_fence(connection, source, listing, generation, inputs)
        connection.execute('''INSERT INTO public.dentro_iaia_discovery_frontier(scan_id,frontier)
            VALUES (%s,%s) ON CONFLICT DO NOTHING''', (scan, Jsonb(_frontier(state))))
    return scan


def _snapshot(connection, scan):
    boundary(connection)
    with connection.transaction():
        row = connection.execute('''SELECT s.inputs,s.next_page,s.terminal,f.frontier,
                s.source_key,s.listing_key,s.route_generation
            FROM public.dentro_iaia_listing_scan s JOIN public.dentro_iaia_discovery_frontier f USING(scan_id)
            WHERE scan_id=%s''', (scan,)).fetchone()
        documents = dict(connection.execute('''SELECT publication_id,document
            FROM public.dentro_iaia_discovery_candidate WHERE scan_id=%s''', (scan,)).fetchall())
    return row, documents


def _cached(connection, scan, url, *, allowance, allow_redirects):
    # A URL can enter the graph again in a role that requires a direct receipt.
    with connection.transaction():
        row = connection.execute('''SELECT p.discovery_evidence->'receipt',d.raw_body,b.storage_bucket,b.byte_count
            FROM public.dentro_iaia_listing_page p LEFT JOIN public.dentro_iaia_institution_document d
              ON d.document_digest=p.body_digest AND p.public_body_digest IS NULL
            LEFT JOIN public.dentro_iaia_public_document_body b ON b.content_digest=p.public_body_digest
            WHERE p.scan_id=%s AND p.source_url=%s AND p.discovery_evidence IS NOT NULL
              AND (%s OR jsonb_array_length(p.discovery_evidence->'receipt'->'hops')=1)
              AND (d.document_digest IS NOT NULL OR b.content_digest IS NOT NULL)
              AND (b.byte_count IS NULL OR b.byte_count <= %s)
            ORDER BY p.page_number LIMIT 1''', (scan, url, allow_redirects, max(allowance, MAX_PUBLIC_PDF_BYTES))).fetchone()
    if row is None:
        return None, None
    receipt, raw, bucket, size = row
    return ({**receipt, 'raw': bytes(raw)}, None) if bucket is None else (receipt, (bucket, size))


def _material(document):
    # Listing hashes, notice positions and retrieval times describe an observation;
    # they must not create a new publication version when official content is unchanged.
    fields = ('publication_id', 'official_url', 'title', 'publication_date', 'provider_id',
              'provider_namespace', 'download_status', 'access_status', 'attachments')
    return {key: document[key] for key in fields if key in document}


def _accept(connection, scan, page, source, listing, documents):
    accepted = [document for document in documents if document['download_status'] == 'acquired'
                or document.get('access_status') == 'restricted_listing_only']
    inserted, observed = 0, 0
    for ordinal, document in enumerate(accepted):
        item = _material(document)
        checksum, native = digest(canonical(item)), document['publication_id']
        item_id = native + ':' + checksum
        exists = connection.execute('''SELECT 1 FROM public.dentro_iaia_listing_item
            WHERE scan_id=%s AND native_id=%s''', (scan, item_id)).fetchone()
        if exists:
            continue
        connection.execute('''INSERT INTO public.dentro_iaia_listing_item
            (scan_id,page_number,ordinal,native_id,item) VALUES (%s,%s,%s,%s,%s)''',
            (scan, page, ordinal, item_id, Jsonb(item)))
        observed += 1
        inserted += connection.execute('''INSERT INTO public.dentro_iaia_listing_edition_version
            (source_key,listing_key,native_id,item_digest,item,first_scan_id,first_page,first_ordinal)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (source, listing, native, checksum, Jsonb(item), scan, page, ordinal)).rowcount
    return inserted, observed


def _commit(connection, scan, page, task, state, changed, receipt, failure=None, *, object_body=None):
    # The longer transaction deliberately keeps body, observations, candidates and
    # next frontier in one atomic boundary; none may survive without the others.
    evidence = {'task': _json(task),
                'receipt': None if receipt is None else {key: value for key, value in receipt.items() if key not in ('raw', 'pdf_spool')},
                'edges': state['edges'], 'gaps': state['gaps']}
    if failure is not None:
        evidence['failure'] = failure
    next_frontier = _frontier({**state, 'edges': [], 'gaps': []})
    checksum = digest(canonical([evidence, changed, next_frontier]))
    boundary(connection)
    with connection.transaction():
        binding = connection.execute('''SELECT source_key,listing_key,route_generation,inputs
            FROM public.dentro_iaia_listing_scan WHERE scan_id=%s''', (scan,)).fetchone()
        route_fence(connection, *binding)
        cursor = connection.execute('''SELECT next_page,terminal FROM public.dentro_iaia_listing_scan
            WHERE scan_id=%s FOR UPDATE''', (scan,)).fetchone()
        previous = connection.execute('''SELECT items_digest FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s AND page_number=%s''', (scan, page)).fetchone()
        if previous:
            if previous[0] != checksum:
                raise StalePage('Competing discovery checkpoint differs')
            return {'page': page, 'replayed': True, 'new_versions': 0}
        if cursor != (page, False):
            raise StalePage('Discovery cursor advanced')
        if object_body is not None:
            record_body(connection, object_body[0], receipt['sha256'], object_body[1])
        elif receipt is not None:
            connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
                VALUES (%s,%s) ON CONFLICT DO NOTHING''', (receipt['sha256'], receipt['raw']))
        connection.execute('''INSERT INTO public.dentro_iaia_listing_page
            (scan_id,page_number,source_url,body_digest,items_digest,item_count,terminal,discovery_evidence,public_body_digest)
            VALUES (%s,%s,%s,%s,%s,0,%s,%s,%s)''',
            (scan, page, task['url'], None if receipt is None else receipt['sha256'], checksum, not state['queue'], Jsonb(evidence),
             None if object_body is None else receipt['sha256']))
        new_versions, count = _accept(connection, scan, page, *binding[:2], changed)
        connection.execute('''UPDATE public.dentro_iaia_listing_page SET item_count=%s
            WHERE scan_id=%s AND page_number=%s''', (count, scan, page))
        for document in changed:
            connection.execute('''INSERT INTO public.dentro_iaia_discovery_candidate(scan_id,publication_id,document)
                VALUES (%s,%s,%s) ON CONFLICT(scan_id,publication_id) DO UPDATE SET document=EXCLUDED.document''',
                (scan, document['publication_id'], Jsonb(document)))
        connection.execute('''UPDATE public.dentro_iaia_discovery_frontier SET frontier=%s WHERE scan_id=%s''',
                           (Jsonb(next_frontier), scan))
        connection.execute('''UPDATE public.dentro_iaia_listing_scan SET next_page=%s,terminal=%s WHERE scan_id=%s''',
                           (page + 1, not state['queue'], scan))
    return {'page': page, 'replayed': False, 'new_versions': new_versions}


def _retry_policy(task, error, now):
    automatic = isinstance(error, (OSError, http.client.HTTPException)) or bool(re.search(r'HTTP (?:408|429|5\d\d)\b', str(error)))
    attempts = task.get('retry_attempts', 0) + 1
    exhausted = automatic and attempts >= 3
    due = datetime.fromtimestamp(now + 30 * 2 ** (attempts - 1), timezone.utc).isoformat() if automatic and not exhausted else None
    return {'mode': 'automatic' if automatic else 'manual', 'attempts': attempts,
            'not_before': due, 'exhausted': exhausted, 'operator_grant': task.get('operator_retry', False)}


def _retry_time(clock):
    if not callable(clock):
        raise ValueError('Retry clock boundary required')
    now = clock()
    if type(now) not in (int, float) or not math.isfinite(now) or not 0 <= now <= 253402300000:
        raise ValueError('Bounded UTC retry clock required')
    return now


def _defer(connection, scan, page, task, state, error, now):
    retry = _retry_policy(task, error, now)
    kind = 'bounded' if retry['mode'] == 'automatic' or 'byte limit' in str(error).lower() else 'blocked'
    failure = {'url': task['url'], 'reason': str(error)[:300], 'kind': kind, 'retry': retry}
    if isinstance(error, ResponseLimit):
        failure.update(code='response_byte_limit', limit_bytes=error.limit,
                       observed_at_least_bytes=error.observed, advertised_bytes=error.advertised)
    document = state['documents'].get(task.get('document_id'))
    changed = []
    if document is not None and document['download_status'] != 'acquired':
        document['download_status'] = kind
        changed.append(document)
    state['gaps'].append(failure)
    state['deferred'].append({'task': _json(task), 'failure': failure, 'retry': retry})
    checkpoint = _commit(connection, scan, page, task, state, changed, None, failure)
    return checkpoint, state['requests'], state['bytes']


def _receive(fetcher, streaming, resources, *, configured, redirects):
    def read(url, allowed, deadline, *, max_bytes):
        if configured:
            result = fetcher(url, allowed, deadline, max_bytes=max_bytes, stream_pdf=streaming, redirects=redirects)
        else:
            result = fetcher(url, allowed, deadline, max_bytes=max_bytes)
        spool = result.get('pdf_spool') if isinstance(result, dict) else None
        if isinstance(spool, PdfSpool):
            resources.callback(spool.close)
        return result
    return read


def _persist_pdf(storage, receipt, deadline, allowance, resources):
    spool = receipt.get('pdf_spool')
    if spool is None:
        spool = replay_spool(receipt['raw'], deadline, allowance)
        resources.callback(spool.close)
    if spool.content_digest != receipt['sha256']:
        raise ValueError('Stored PDF spool differs from validated source receipt')
    storage.ensure_spooled(spool, deadline=deadline)
    if time.monotonic() > deadline:
        raise TimeoutError('Handoff deadline elapsed before the verified PDF checkpoint')
    receipt['public_body_bytes'] = spool.size
    return storage.bucket, spool.size


def _advance(connection, scan, row, documents, fetcher, deadline, retry_clock, *, storage, plan, configured, redirects):
    with ExitStack() as resources:
        allowance, streaming = plan
        scoped = _receive(fetcher, streaming, resources, configured=configured, redirects=redirects)
        return _advance_task(connection, scan, row, documents, scoped, deadline, retry_clock,
                             storage=storage, plan=plan, resources=resources, redirects=redirects)


def _advance_task(connection, scan, row, documents, fetcher, deadline, retry_clock, *, storage, plan, resources, redirects):
    config = row[0]['handoff']
    state = _initial_state(config['notice'], config['policy'], tuple(config['window']),
                           dict(DEFAULT_LIMITS), fetcher, False)
    _restore(row[3], state)
    allowance, streaming = plan
    state['limits']['bytes'] = max(state['limits']['bytes'], allowance)
    state.update(durable=True, documents=documents, deadline=deadline, task_allowance=allowance,
                 stream_pdf=streaming, redirects=redirects)
    task = state['queue'].popleft()
    task['attempt_number'] = task.get('retry_attempts', 0) + 1
    cached, object_body = _cached(connection, scan, task['url'], allowance=allowance,
                                  allow_redirects=redirects == 'navigation')
    if object_body is not None and (storage is None or storage.bucket != object_body[0]
            or cached.get('public_body_bytes') != object_body[1]
            or not storage.verify(cached['sha256'], object_body[1], deadline=deadline)):
        raise StorageError('Cached public PDF receipt is unavailable in its configured storage namespace')
    if cached is not None:
        state['receipts'][task['url']] = cached
    before = {key: canonical(value) for key, value in documents.items()}
    stored_frontier = canonical(_json(row[3]))
    try:
        _visit(task, state)
        if time.monotonic() > deadline:
            raise TimeoutError('Handoff deadline exceeded; current task remains pending')
        if task['url'] not in state['receipts']:
            raise ValueError('Rejected response remains pending; no accepted source receipt')
    except StalePage:
        raise
    except (OSError, ValueError, http.client.HTTPException) as error:
        # A deadline may expire after parsing. Discard all uncommitted derivations
        # before deferring the exact original task, including its retry counter.
        _restore(decode(stored_frontier), state)
        state['queue'].popleft()
        state['documents'] = {key: decode(value) for key, value in before.items()}
        if state['requests'] and redirects == 'navigation':
            state['requests'] = MAX_HTTP_HOPS
        return _defer(connection, scan, row[1], task, state, error, _retry_time(retry_clock))
    changed = [document for key, document in state['documents'].items()
               if before.get(key) != canonical(document)]
    source_receipt = state['receipts'][task['url']]
    if object_body is None and streaming and source_receipt['content_type'] == 'application/pdf':
        object_body = _persist_pdf(storage, source_receipt, deadline, allowance, resources)
    receipt = _commit(connection, scan, row[1], task, state, changed, source_receipt, object_body=object_body)
    used_requests = len(source_receipt['hops']) if state['requests'] else 0
    return receipt, used_requests, state['bytes']


def _retry_deferred(connection, scan, now, explicit):
    row, _ = _snapshot(connection, scan)
    with connection.transaction():
        route_fence(connection, *row[4:], row[0])
        connection.execute('SELECT scan_id FROM public.dentro_iaia_listing_scan WHERE scan_id=%s FOR UPDATE', (scan,))
        frontier = connection.execute('''SELECT frontier FROM public.dentro_iaia_discovery_frontier
            WHERE scan_id=%s''', (scan,)).fetchone()[0]
        deferred = frontier.get('deferred', [])
        if frontier['queue']:
            if explicit and deferred:
                raise ValueError('Complete eligible graph tasks before explicitly retrying deferred resources')
            return
        selected, waiting = [], []
        for item in deferred:
            retry = item.get('retry', {'mode': 'manual', 'attempts': 1, 'not_before': None, 'exhausted': False})
            due = retry['mode'] == 'automatic' and not retry['exhausted'] and datetime.fromisoformat(retry['not_before']).timestamp() <= now
            if explicit or due:
                selected.append({**item['task'], 'retry_attempts': retry['attempts'], 'operator_retry': explicit})
            else:
                waiting.append(item)
        if selected:
            frontier['queue'].extend(selected)
            frontier['deferred'] = waiting
            connection.execute('''UPDATE public.dentro_iaia_discovery_frontier SET frontier=%s WHERE scan_id=%s''',
                               (Jsonb(frontier), scan))
            connection.execute('UPDATE public.dentro_iaia_listing_scan SET terminal=false WHERE scan_id=%s', (scan,))


def run(connection, source, listing, inputs, *, route_generation, max_tasks=10, seconds=60, fetcher=None,
        retry_deferred=False, retry_clock=time.time, public_storage=None):
    """Resume exact pending graph work and commit observations with its cursor atomically."""
    from rebuild.listings.protocol import validate_inputs
    validate_inputs(inputs)
    if inputs['adapter'] != 'handoff-v1':
        raise ValueError('Durable traversal requires handoff-v1')
    if type(max_tasks) is not int or not 1 <= max_tasks <= 366 or type(seconds) is not int or not 1 <= seconds <= 150:
        raise ValueError('Bounded graph task and time budgets required')
    if fetcher is not None and not callable(fetcher):
        raise ValueError('HTTP boundary callable required')
    if type(retry_deferred) is not bool:
        raise ValueError('Explicit deferred retry flag required')
    if public_storage is not None and not isinstance(public_storage, PublicStorage):
        raise ValueError('Configured public-only PDF storage required')
    now = _retry_time(retry_clock)
    scan = _open(connection, source, listing, inputs, route_generation)
    _retry_deferred(connection, scan, now, retry_deferred)
    deadline, receipts, requests, size = time.monotonic() + seconds, [], 0, 0
    config = inputs['handoff']
    configured = fetcher is None
    fetcher = scoped_fetcher(config['policy']) if configured else fetcher
    for _ in range(max_tasks):
        row, documents = _snapshot(connection, scan)
        if row[2] or time.monotonic() >= deadline:
            break
        task = row[3]['queue'][0]
        navigation = not task['event'] and (task['depth'] == 0 or task.get('kind') == 'navigation')
        request_allowance = MAX_HTTP_HOPS if navigation else 1
        if requests + request_allowance > DEFAULT_LIMITS['requests']:
            break
        plan = reserve_task(task, documents, size, enabled=public_storage is not None,
                            policy=config['policy'] if configured and not navigation else None)
        if plan is None:
            break
        receipt, used_requests, used_bytes = _advance(connection, scan, row, documents, fetcher, deadline, retry_clock,
                                                       storage=public_storage, plan=plan, configured=configured,
                                                       redirects='navigation' if navigation else 'direct')
        receipts.append(receipt)
        requests += used_requests
        size += used_bytes
    row, documents = _snapshot(connection, scan)
    with connection.transaction():
        gaps = connection.execute('''SELECT coalesce(sum(jsonb_array_length(discovery_evidence->'gaps')),0)
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s''', (scan,)).fetchone()[0]
    deferred = len(row[3].get('deferred', []))
    retries = [item['retry'] for item in row[3].get('deferred', []) if 'retry' in item]
    waiting = [retry['not_before'] for retry in retries if retry['mode'] == 'automatic' and not retry['exhausted']]
    status = 'bounded' if not row[2] or deferred else ('incomplete' if gaps or not documents else 'complete_supported_graph')
    return {'scan_id': scan, 'next_page': row[1], 'terminal': row[2], 'pending_tasks': len(row[3]['queue']),
            'pages': receipts, 'documents': len(documents), 'requests': requests, 'reserved_bytes': size,
            'status': status, 'gaps': int(gaps),
            'deferred_tasks': deferred,
            'retry_waiting_tasks': len(waiting), 'retry_exhausted_tasks': sum(retry['exhausted'] for retry in retries),
            'next_retry_at': min(waiting) if waiting else None,
            'acquired_documents': sum(document['download_status'] == 'acquired' for document in documents.values())}
