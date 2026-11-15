"""Index official edition PDFs independently of concurso workspaces and document traversal."""
import json
import time
import re
from datetime import datetime, timezone
from contextlib import nullcontext

from collectors.archive import ArchiveEvidenceUnavailable
from collectors.protocols import permitted_record_target
from .document_quality import POLICY_VERSION
from .ingestion_acts import advance_acts
from .ingestion_gazette_validation import pin_gazette_batch, indexed_valid_pages, refresh_index_completeness, require_act_pages
from .ingestion_authority import _archived_record, require_authority, qualified_definition
from .ingestion_discovery import lock_record_keys, retain_derived_record, reserve_inspection
from .catalog_window import catalog_window
from collectors.listing_records import _published_date
from .ingestion_page_cache import obtain_native_batch, retain_native_batch
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import IngestionContention, encode, identifier, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .pdf_text import ExtractionError
from .observation_operations import begin_write, complete_write, input_identity


class GazetteListingUnavailable(ValueError):
    """An official edition or reader needs renewed source evidence."""


def register_edition(repo, source_id, record_key, resource_key, raw_revision, partition, lane='current', connection=None):
    """Admit only a gazette edition evidenced by a verified official typed listing."""
    for value in (source_id, record_key, resource_key, partition):
        identifier(value)
    if type(raw_revision) is not int or raw_revision < 1 or lane not in ('current', 'historical'):
        raise ValueError('Invalid gazette raw revision')
    reader, record, registry_id, definition, observed = _verified_edition_listing(repo, source_id, record_key, connection)
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
        current = require_authority(db, registry_id)
        if qualified_definition(current) != definition or reader_status(db, source_id)['reader_revision'] != reader['reader_revision']:
            raise RouteChanged('Gazette reader changed before indexing admission')
        suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
        latest_record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                                   (source_id, record_key)).fetchone()
        if latest_record is None or latest_record['revision'] != record['revision']:
            raise RouteChanged('Gazette listing record changed before admission')
        if observed['published_at'] is not None and observed['published_at'] < catalog_window()['from_date']:
            db.execute("UPDATE discovery_records SET outcome='outside_window' WHERE source_id=? AND record_key=? AND revision=?",
                       (source_id, record_key, record['revision']))
            return None
        raw = db.execute('SELECT payload FROM resource_versions WHERE resource_key=? AND revision=?', (resource_key, raw_revision)).fetchone()
        if raw is None:
            raise ValueError('Gazette edition requires immutable downloaded bytes')
        document = json.loads(raw['payload'])
        edition_url = observed.get('document_url') or observed['url']
        if (document['media_type'] != 'application/pdf' or document.get('url') != edition_url
                or not permitted_record_target(definition, edition_url, 'publication')):
            raise GazetteListingUnavailable('Gazette bytes do not match the permitted edition record')
        index_policy = {'reader_revision': reader['reader_revision'], 'reader_fingerprint': reader['fingerprint'],
                        'native_policy_version': POLICY_VERSION, 'boundary_policy_version': 1}
        policy_id = _index_policy(db, index_policy)
        key = identity({'resource': resource_key, 'raw_revision': raw_revision, 'policy': index_policy, 'partition': partition})
        # Serialize index registration with resource-wide replay eligibility checks.
        lock = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?' + lock,
                              (resource_key,)).fetchone()
        if resource is None or resource['raw_revision'] != raw_revision:
            raise RouteChanged('Gazette edition bytes changed before index registration')
        grouped = db.execute('''SELECT 1 FROM gazette_replay_groups grouped
            JOIN gazette_indexing owner ON owner.id=grouped.index_id
            JOIN gazette_index_lanes lane ON lane.index_id=owner.id
            WHERE owner.resource_key=? AND owner.raw_revision=? AND lane.source_id=?
              AND grouped.phase<>'complete' LIMIT 1''', (resource_key, raw_revision, source_id)).fetchone()
        if grouped is not None:
            raise IngestionContention('Gazette group must finish staging and release before refreshing its indexes')
        pending = db.execute("""SELECT 1 FROM gazette_replay_events event JOIN gazette_indexing index_row
            ON index_row.id=event.index_id WHERE index_row.resource_key=? AND index_row.raw_revision=?
            AND event.source_id=? AND (event.state<>'complete' OR (index_row.id<>? AND index_row.state<>'complete')) LIMIT 1""",
            (resource_key, raw_revision, source_id, key)).fetchone()
        if pending is not None:
            raise IngestionContention('Another edition index is reconciling this gazette resource')
        policy = db.execute('SELECT revision,payload FROM ingestion_processing_policy WHERE id=1').fetchone()
        payload = {'source_id': source_id, 'registry_id': registry_id, 'record_key': record_key, 'record_revision': record['revision'],
            'reader_revision': reader['reader_revision'], 'document': document, 'definition': definition,
            'processing_policy': json.loads(policy['payload']), 'processing_policy_revision': policy['revision'],
            'native_policy_version': POLICY_VERSION, 'lane': lane,
            'cursor': 1, 'act_cursor': {'open': None}, 'total_pages': None, 'gaps': 0,
            'edition_date': observed['published_at'], 'generation': 1, '_ingestion_fence': fence}
        db.execute("INSERT INTO gazette_indexing VALUES (?,?,?,?,?,?,'ready') ON CONFLICT DO NOTHING",
                   (key, resource_key, raw_revision, policy_id, partition, encode(payload)))
        previous_lane = db.execute('SELECT lane FROM gazette_index_lanes WHERE index_id=?', (key,)).fetchone()
        if previous_lane is not None and previous_lane['lane'] != lane:
            raise ValueError('An edition lane cannot change without an explicit migration')
        db.execute('INSERT INTO gazette_index_lanes VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
            (key, source_id, partition, lane, observed['published_at']))
        _refresh_index_context(db, key, payload)
    return key


def _verified_edition_listing(repo, source_id, record_key, connection=None):
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        reader = reader_status(db, source_id)
        channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone()
        record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?', (source_id, record_key)).fetchone()
        if channel is None or record is None or reader['state'] != 'enumeration_ready':
            raise GazetteListingUnavailable('Gazette indexing requires a validated listing reader and record')
        registry_id = json.loads(channel['payload'])['registry_source_id']
        entry = require_authority(db, registry_id)
    definition = qualified_definition(entry)
    try:
        observed, _ = _archived_record(json.loads(record['payload']), definition)
    except ArchiveEvidenceUnavailable:
        raise
    except ValueError as error:
        raise GazetteListingUnavailable('Gazette listing evidence cannot be revalidated') from error
    if entry['kind'] != 'gazette' or observed['record_type'] not in ('publication', 'unresolved'):
        raise GazetteListingUnavailable('Only a gazette edition listing can admit edition indexing')
    return reader, record, registry_id, definition, observed


def _index_policy(db, descriptor):
    fingerprint = identity(descriptor)
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(74201945)')
    current = db.execute('SELECT id FROM gazette_index_policies WHERE fingerprint=?', (fingerprint,)).fetchone()
    if current is not None:
        return current['id']
    key = db.execute('SELECT COALESCE(MAX(id),0)+1 FROM gazette_index_policies').fetchone()[0]
    db.execute('INSERT INTO gazette_index_policies VALUES (?,?,?)', (key, fingerprint, encode(descriptor)))
    return key


def _refresh_index_context(db, key, desired):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?' + suffix, (key,)).fetchone()
    old = json.loads(row['payload'])
    if (all(old[name] == desired[name] for name in ('record_revision', 'processing_policy_revision', '_ingestion_fence'))
            and old.get('waiting_reason') not in ('gazette_replay_input_changed', 'gazette_replay_peer_not_ready')):
        return
    if db.execute("SELECT 1 FROM gazette_replay_events WHERE index_id=? AND state<>'complete'", (key,)).fetchone():
        raise RouteChanged('Prior gazette replay requires retraction before changing context')
    db.execute('INSERT INTO gazette_index_contexts VALUES (?,?,?) ON CONFLICT DO NOTHING', (key, old['generation'], row['payload']))
    desired['generation'] = old['generation'] + 1
    db.execute("UPDATE gazette_indexing SET payload=?,state='ready' WHERE id=?", (encode(desired), key))


def schedule_edition(repo, index_id, connection=None):
    """Queue one stable edition task without duplicating already completed or exhausted work."""
    identifier(index_id)
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        row = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (index_id,)).fetchone()
        if row is None:
            return None
        state=refresh_index_completeness(db,row,json.loads(row['payload']))
        if state not in ('ready', 'running'):
            return None
        payload = json.loads(row['payload'])
        guard_routes(db, 'ingestion_gazette', payload)
        from .ingestion_history_frontier import history_admission
        if not history_admission(db, index_id):
            return None
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT payload FROM gazette_indexing WHERE id=?' + suffix, (index_id,)).fetchone()
        if current['payload'] != row['payload']:
            raise RouteChanged('Edition context changed during dispatch')
        target = {'index_id': index_id, 'source_id': payload['source_id'], 'record_key': payload['record_key'],
                  'record_revision': payload['record_revision'], 'generation': payload['generation'], '_ingestion_fence': payload['_ingestion_fence']}
        key = 'gazette_index:' + index_id
        inserted = JobQueue(repo).enqueue('ingestion_gazette', key, target, transaction=db)
        queued = db.execute('SELECT id,state,payload FROM worker_jobs WHERE job_key=?' + suffix, (key,)).fetchone()
        if queued['state'] in ('queued', 'dead') and json.loads(queued['payload']).get('generation') != target['generation']:
            db.execute("UPDATE worker_jobs SET state='queued',payload=?,attempts=0,available_at=?,last_error=NULL WHERE id=?",
                       (encode(target), int(time.time()), queued['id']))
            return queued['id']
        return inserted


def _index_context(db, job, lock_execution=True):
    if not isinstance(job, dict) or job.get('kind') != 'ingestion_gazette' or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid gazette indexing task')
    guard_routes(db, job['kind'], job['payload'])
    key = identifier(job['payload'].get('index_id'))
    row = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (key,)).fetchone()
    if row is None or job['job_key'] != 'gazette_index:' + key:
        raise ValueError('Invalid gazette indexing job')
    payload = json.loads(row['payload'])
    if (payload['source_id'] != job['payload']['source_id'] or payload['_ingestion_fence'] != job['payload']['_ingestion_fence']):
        raise RouteChanged('Gazette execution has different source ownership')
    if (job['payload'].get('record_key') != payload['record_key'] or job['payload'].get('record_revision') != payload['record_revision']
            or job['payload'].get('generation') != payload['generation']):
        raise RouteChanged('Gazette execution has a superseded context generation')
    entry = require_authority(db, payload['registry_id'])
    reader = reader_status(db, payload['source_id'])
    if (reader['state'] != 'enumeration_ready' or reader['reader_revision'] != payload['reader_revision']
            or payload['native_policy_version'] != POLICY_VERSION
            or qualified_definition(entry) != payload['definition']):
        raise RouteChanged('Gazette authority or reader changed')
    lock_record_keys(db, payload['source_id'], [payload['record_key']])
    record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                        (payload['source_id'], payload['record_key'])).fetchone()
    if record is None or record['revision'] != payload['record_revision']:
        raise RouteChanged('Gazette edition listing evidence was superseded')
    from .page_validation_replay_state import validation_replay_current
    if not validation_replay_current(db,payload):
        raise RouteChanged('Gazette validation replay inputs changed')
    if not lock_execution:
        return dict(row), payload
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?' + suffix, (row['resource_key'],)).fetchone()
    if resource['raw_revision'] != row['raw_revision']:
        raise RouteChanged('Gazette edition bytes were superseded')
    locked = db.execute('SELECT payload FROM gazette_indexing WHERE id=?' + suffix, (key,)).fetchone()
    if locked['payload'] != row['payload']:
        raise RouteChanged('Gazette cursor changed while acquiring its locks')
    verify_lease(db, job)
    return dict(row), payload


def advance_edition(repo, job, native_reader=None, metadata_reader=None):
    """Checkpoint at most eight native pages and separately bounded acts in one leased turn."""
    from .page_validation_ingress import prepare_cpu_validation, require_cpu_policy
    validation_runtime=prepare_cpu_validation()
    with transaction(repo) as db:
        row, payload = _index_context(db, job)
        if validation_runtime is not None:
            policy_id=require_cpu_policy(db,payload['document']['sha256'],validation_runtime)
            validation_runtime={**validation_runtime,'expected_policy':policy_id}
        if row['state'] == 'complete' or payload['cursor'] is None:
            raise ValueError('Edition has no runnable native indexing work')
        policy = payload['processing_policy']
        if (type(policy['native_pages']) is not int or not 1 <= policy['native_pages'] <= 8
                or type(policy['batch_seconds']) is not int or not 1 <= policy['batch_seconds'] <= 120):
            raise ValueError('Invalid persisted indexing policy')
        db.execute("UPDATE gazette_indexing SET state='running' WHERE id=?", (row['id'],))
    preview = payload['edition_date'] is None
    if preview:
        budget = reserve_inspection(repo, job, payload['record_key'], payload['record_revision'], {'file_previews': 1, 'active_seconds': 30})
        if not budget['allowed']:
            return _pause_edition(repo, job, 'edition_date_inspection_budget_exhausted')
    try:
        batch = obtain_native_batch(repo, payload['document'], payload['cursor'],
                                    1 if preview else policy['native_pages'], 30 if preview else policy['batch_seconds'], reader=native_reader)
    except (OSError, ExtractionError) as error:
        return _fail_edition(repo, job, type(error).__name__)
    from .ingestion_annex_index import attach_internal_links, resolve_batch_annexes
    boundary=payload['definition']['config'].get('act_boundary', {})
    parser_pages=[{**page} for page in batch['pages']]
    if batch['pages'] and 'annex_start_pattern' in boundary:
        if metadata_reader is None:
            raise ValueError('Annex indexing requires a supervised metadata reader')
        try:
            batch['link_metadata']=metadata_reader(payload['document'],batch['pages'])
            attach_internal_links(payload['document'],parser_pages,boundary,batch['link_metadata'])
        except (OSError,ExtractionError) as error:
            return _fail_edition(repo,job,type(error).__name__)
    acts = advance_acts(payload['act_cursor'], parser_pages, payload['definition']['config'].get('act_boundary', {}),
                        at_end=batch['next_page'] is None)
    acts['acts'] = resolve_batch_annexes(repo, row, payload, acts['acts'])
    return _checkpoint_edition(repo, job, payload, batch, acts, validation_runtime)


def _checkpoint_edition(repo, job, payload, batch, acts, validation_runtime=None):
    inputs = [input_identity({'pages': batch['pages'], 'acts': acts['acts']})] if acts['acts'] else []
    operation = None
    run_id = None
    with transaction(repo) as db:
        planned, _ = _index_context(db, job, lock_execution=False)
        _lock_act_records(db, planned, payload, acts['acts'])
        row, current = _index_context(db, job)
        if current != payload:
            raise RouteChanged('Edition batch was superseded')
        pinned_pages=pin_gazette_batch(db,row,current,batch)
        if payload['act_cursor']['open'] is not None:
            require_act_pages(db,payload['document']['sha256'],payload['act_cursor']['open'].get('page_evidence',{}))
        pending = payload['act_cursor'].get('heading')
        if pending:
            require_act_pages(db, payload['document']['sha256'],
                {str(item['locator']['page']): item['evidence'] for item in pending['lines']})
        retain_native_batch(db, payload['document']['sha256'], batch)
        if 'link_metadata' in batch:
            from .ingestion_gazette_link_cache import retain_link_pages
            retain_link_pages(db,payload['document']['sha256'],batch['link_metadata'])
        candidates=[{'stage':page.get('_page_stage','native'),'page':page} for page in batch['pages']
                    if page['page'] not in pinned_pages]
        if validation_runtime is not None and candidates:
            from .page_validation_ingress import handoff_cpu_pages
            handoff_cpu_pages(db,repo,payload['document'],payload,candidates,validation_runtime)
        for page in batch['pages']:
            db.execute('''INSERT INTO gazette_index_pages VALUES (?,?,?)
                ON CONFLICT(index_id,page) DO UPDATE SET accepted=excluded.accepted''',
                       (row['id'], page['page'], int(page['validation']['accepted'])))
        from .ingestion_gazette_repair import schedule_page_repair, schedule_vision_repair
        schedule_page_repair(db, repo, row, current)
        schedule_vision_repair(db, repo, row, current)
        current.update(cursor=batch['next_page'], act_cursor=acts['cursor'], total_pages=batch['total_pages'],
                       gaps=current['gaps'] + len(acts['gaps']))
        if current['edition_date'] is None:
            proof = _edition_date(batch['pages'], current['definition']['config'].get('document', {}))
            if proof is not None:
                current.update(edition_date=proof['value'], edition_date_evidence=proof)
            else:
                current['waiting_reason'] = 'edition_date_unresolved'
        outside = current['edition_date'] is not None and current['edition_date'] < catalog_window()['from_date']
        if outside:
            current['waiting_reason'] = 'edition_outside_window'
            db.execute("UPDATE discovery_records SET outcome='outside_window' WHERE source_id=? AND record_key=?",
                       (current['source_id'], current['record_key']))
        else:
            if acts['acts']:
                operation = begin_write(db, current['source_id'], 'gazette_index',
                    {'cursor': payload['cursor'], 'act_cursor': input_identity(payload['act_cursor']),
                     'raw_revision': row['raw_revision'], 'policy': payload['processing_policy_revision']}, inputs, job=job,
                    request={'index': row['id'], 'generation': current['generation']})
                if operation['run_id'] is not None:
                    raise RouteChanged('This exact edition checkpoint already committed')
            run_id = _derived_run(db, row, current, batch) if acts['acts'] else None
            records = [_retain_act(db, row, current, act, run_id) for act in acts['acts']]
            from .ingestion_listing import request_record_admission
            for record in records:
                if record is not None:
                    request_record_admission(db, repo, current['source_id'], record['record_key'], record['revision'],
                                     current['_ingestion_fence'], current.get('lane', 'current'))
        generation = repo._json_field(db, 'payload', 'index_generation')
        unresolved = db.execute("SELECT COUNT(*) FROM gazette_index_acts WHERE index_id=? AND state='unresolved' AND CAST(" + generation + " AS TEXT)=?", (row['id'], str(current['generation']))).fetchone()[0]
        indexed = indexed_valid_pages(db,row,current)
        complete = (not outside and current['cursor'] is None and current['edition_date'] is not None
                    and current['gaps'] == 0 and unresolved == 0 and indexed == current['total_pages'])
        state = 'complete' if complete else 'partial' if outside or current['cursor'] is None or current['edition_date'] is None else 'ready'
        if not batch['pages']:
            return _fail_checkpoint(db, job, row, current, 'native_batch_no_progress')
        current.pop('last_error', None)
        db.execute('UPDATE gazette_indexing SET payload=?,state=? WHERE id=?', (encode(current), state, row['id']))
        queue_state = 'queued' if state == 'ready' else 'succeeded'
        db.execute('''UPDATE worker_jobs SET state=?,attempts=CASE WHEN ? THEN 0 ELSE attempts END,
            lease_token=NULL,lease_until=NULL,available_at=?,updated_at=?,last_error=NULL WHERE id=?''',
            (queue_state, bool(batch['pages']), int(time.time()), int(time.time()), job['id']))
        if run_id is not None:
            complete_write(db, operation, run_id)
    return Acknowledged(state)


def _lock_act_records(db, index, edition, acts):
    keys = []
    for act in acts:
        unit = act.get('unit_key') or 'unresolved:' + identity({'start': act['start'], 'index': index['id']})
        if act.get('annex_relationship'):
            keys.append(identity({'resource':index['resource_key'], 'unit':act['annex_relationship']['parent_unit_key']}))
        alternatives = (unit, 'conflict:' + identity({'unit': unit, 'start': act['start']}))
        keys.extend(identity({'resource': index['resource_key'], 'unit': candidate}) for candidate in alternatives)
    lock_record_keys(db, edition['source_id'], keys)


def _edition_date(pages, document_config):
    pattern = document_config.get('edition_date_pattern')
    if pattern is None:
        return None
    matches = [{'value': _published_date(match['date']), 'page': page['page'], 'literal': match[0]}
        for page in pages if page['validation']['accepted'] for line in page['text'].splitlines()
        for match in re.finditer(pattern, line)]
    dates = {match['value'] for match in matches if match['value'] is not None}
    return matches[0] if len(dates) == 1 and matches[0]['value'] is not None else None


def _fail_edition(repo, job, reason):
    with transaction(repo) as db:
        row, payload = _index_context(db, job)
        return _fail_checkpoint(db, job, row, payload, reason)


def _pause_edition(repo, job, reason):
    with transaction(repo) as db:
        row, payload = _index_context(db, job)
        payload['waiting_reason'] = reason
        db.execute("UPDATE gazette_indexing SET payload=?,state='partial' WHERE id=?", (encode(payload), row['id']))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
    return Acknowledged('partial')


def _fail_checkpoint(db, job, row, payload, reason):
    exhausted = job['attempts'] >= job['max_attempts']
    payload['last_error'] = reason
    db.execute('UPDATE gazette_indexing SET payload=?,state=? WHERE id=?',
               (encode(payload), 'blocked' if exhausted else 'ready', row['id']))
    now = int(time.time())
    db.execute('''UPDATE worker_jobs SET state=?,available_at=?,updated_at=?,last_error=?,lease_token=NULL,lease_until=NULL WHERE id=?''',
        ('dead' if exhausted else 'queued', now + min(3600, 30 * 2 ** (job['attempts'] - 1)), now, reason, job['id']))
    return Acknowledged('blocked' if exhausted else 'retry')


def _derived_run(db, index, edition, batch):
    result = {'collection_mode': 'gazette_index', 'edition_index_id': index['id'],
        'raw_revision': index['raw_revision'], 'context_generation': edition['generation'],
        'pages_indexed': [page['page'] for page in batch['pages']],
        'archive_key': edition['document']['archive_key'], 'sha256': edition['document']['sha256']}
    inserted = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
        (edition['source_id'], 'partial', datetime.now(timezone.utc).isoformat(), encode(result)))
    return inserted.lastrowid


def _retain_act(db, index, edition, act, run_id):
    act = {**act, 'index_generation': edition['generation']}
    if act.get('is_annex') and act['boundary_confirmed']:
        from .ingestion_annex_index import annex_parent_current
        parent_key = annex_parent_current(db, index, edition, {key:value for key,value in act.items() if key != 'index_generation'})
    else:
        parent_key = None
    unit = act.get('unit_key') or 'unresolved:' + identity({'start': act['start'], 'index': index['id']})
    old = db.execute('SELECT state,payload FROM gazette_index_acts WHERE index_id=? AND unit_key=?', (index['id'], unit)).fetchone()
    previous = json.loads(old['payload']) if old is not None else None
    if previous is not None:
        _archive_act_version(db, index['id'], unit, old['state'], previous)
    conflict = previous is not None and previous.get('index_generation') == act['index_generation'] and any(
        previous.get(name) != act.get(name) for name in ('start', 'end', 'issuer', 'native_id'))
    if conflict:
        unit = 'conflict:' + identity({'unit': unit, 'start': act['start']})
        act = {**act, 'boundary_confirmed': False, 'reason': 'conflicting_act_identity'}
        old_conflict = db.execute('SELECT state,payload FROM gazette_index_acts WHERE index_id=? AND unit_key=?',
                                  (index['id'], unit)).fetchone()
        if old_conflict is not None:
            _archive_act_version(db, index['id'], unit, old_conflict['state'], json.loads(old_conflict['payload']))
    _archive_act_version(db, index['id'], unit, 'confirmed' if act['boundary_confirmed'] else 'unresolved', act)
    db.execute('''INSERT INTO gazette_index_acts VALUES (?,?,?,?) ON CONFLICT(index_id,unit_key)
        DO UPDATE SET state=excluded.state,payload=excluded.payload''',
        (index['id'], unit, 'confirmed' if act['boundary_confirmed'] else 'unresolved', encode(act)))
    if act.get('is_annex'):
        if parent_key is not None:
            parent = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?', (edition['source_id'], parent_key)).fetchone()
            if parent is not None:
                db.execute("UPDATE discovery_records SET outcome='enumerated' WHERE source_id=? AND record_key=? AND outcome='admitted'", (edition['source_id'], parent_key))
                return {'record_key':parent_key, 'revision':parent['revision']}
        return
    if not act['has_concurso'] and act.get('candidate_evidence') is None:
        return
    document = edition['document']
    locator = {'resource_key': index['resource_key'], 'raw_revision': index['raw_revision'], 'unit_key': unit,
               'start': act['start'], 'end': act['end']}
    closing=act.get('closing_evidence')
    if closing is not None:
        from .ingestion_gazette_validation import require_act_closing
        require_act_closing(db,document['sha256'],closing)
        locator['closing_evidence']=closing
    pages = act.get('page_evidence', {})
    if act['boundary_confirmed']:
        require_act_pages(db,document['sha256'],pages)
    if pages:
        locator['page_evidence'] = pages
    record = {'record_key': identity({'resource': index['resource_key'], 'unit': unit}),
        'record_type': 'contest_candidate' if act['boundary_confirmed'] and act['has_concurso'] else 'unresolved',
        'record_locator': {'act_key': unit}, 'title': act['title'], 'institution': act['issuer'],
        'url': document['url'].split('#', 1)[0] + '#act-' + identity({'unit': unit})[:24],
        'excerpt': act['excerpt'], 'published_at': edition['edition_date'],
        'field_evidence': {'selection': act.get('candidate_evidence')},
        'source_definition': edition['definition'], 'geography': edition['definition']['geography'],
        'unit_locator': locator, 'boundary_evidence': {'confirmed': act['boundary_confirmed'], 'reason': act['reason'],
            'archive_key': document['archive_key'], 'sha256': document['sha256']}}
    if 'closing_evidence' in act:
        record['boundary_evidence']['closing']=act['closing_evidence']
    revision = retain_derived_record(db, edition['source_id'], run_id, record)
    if previous is not None and previous.get('index_generation') != act['index_generation']:
        # An unchanged act can regain authority after its earlier generation was fenced.
        db.execute("""UPDATE discovery_records SET outcome='enumerated' WHERE source_id=?
            AND record_key=? AND revision=? AND outcome='admitted'""",
            (edition['source_id'], record['record_key'], revision))
    return {'record_key': record['record_key'], 'revision': revision}


def _archive_act_version(db, index_id, unit, state, act):
    # Not every unresolved act becomes a discovery record, so its previous
    # bounded evidence must survive replacement independently of that table.
    db.execute('''INSERT INTO gazette_index_act_versions VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
               (index_id, unit, identity({'state': state, 'act': act}), state, encode(act), int(time.time())))
