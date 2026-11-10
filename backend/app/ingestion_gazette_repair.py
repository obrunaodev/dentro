"""Repair rejected gazette pages without changing already indexed act boundaries."""
import json
import os
import time
import sys
import tempfile

from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_gazette import _index_context
from .ingestion_pdf import archived_pdf_path
from .ingestion_routes import guard_routes
from .ingestion_storage import identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .pdf_text import ExtractionError


def schedule_page_repair(db, repo, index, edition):
    """Keep at most one outstanding page repair per edition generation."""
    prefix = 'gazette_repair:' + index['id'] + ':' + str(edition['generation']) + ':'
    from .page_validation_readers import required_policy
    if required_policy(db,edition['document']['sha256']) is not None:
        from .ingestion_page_plan import page_plan
        plan=page_plan(db,edition['document']['sha256'])
        if plan['stage'] not in ('layout','ocr'):
            return
        payload={'gazette_repair':{'index_id':index['id'],'page':plan['first']},'index_id':index['id'],
            'source_id':edition['source_id'],'record_key':edition['record_key'],'record_revision':edition['record_revision'],
            'generation':edition['generation'],'_ingestion_fence':edition['_ingestion_fence']}
        if db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",(prefix+'%',)).fetchone():
            return
        return JobQueue(repo).enqueue('ingestion_'+plan['stage'],prefix+str(plan['first']),payload,transaction=db)
    active = db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",
                        (prefix + '%',)).fetchone()
    if active is not None:
        return
    accepted = repo._json_field(db, 'v.validation', 'accepted')
    row = db.execute("""SELECT p.page FROM gazette_index_pages p WHERE p.index_id=? AND p.accepted=0
        AND NOT EXISTS (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT))
        AND NOT EXISTS (SELECT 1 FROM document_page_versions v WHERE v.digest=? AND v.policy_version=?
            AND v.page=p.page AND """ + accepted + """ IN ('true','1'))
        AND NOT (EXISTS (SELECT 1 FROM document_page_versions layout WHERE layout.digest=? AND layout.policy_version=?
            AND layout.page=p.page AND layout.stage='layout') AND EXISTS
            (SELECT 1 FROM document_page_versions ocr WHERE ocr.digest=? AND ocr.policy_version=?
            AND ocr.page=p.page AND ocr.stage='ocr')) ORDER BY p.page LIMIT 1""",
        (index['id'], prefix, edition['document']['sha256'], edition['native_policy_version'],
         edition['document']['sha256'], edition['native_policy_version'],
         edition['document']['sha256'], edition['native_policy_version'])).fetchone()
    if row is None:
        return
    number = row['page']
    payload = {'gazette_repair': {'index_id': index['id'], 'page': number},
               'index_id': index['id'], 'source_id': edition['source_id'], 'record_key': edition['record_key'],
               'record_revision': edition['record_revision'], 'generation': edition['generation'],
               '_ingestion_fence': edition['_ingestion_fence']}
    layout = db.execute("SELECT 1 FROM document_page_versions WHERE digest=? AND policy_version=? AND page=? AND stage='layout'",
                        (edition['document']['sha256'], edition['native_policy_version'], number)).fetchone()
    kind = 'ingestion_ocr' if layout is not None else 'ingestion_layout'
    return JobQueue(repo).enqueue(kind, prefix + str(number), payload, transaction=db)



def schedule_vision_repair(db, repo, index, edition):
    """Bound pending model work separately so CPU repair does not wait for the GPU."""
    from .page_validation_readers import required_policy
    if required_policy(db,edition['document']['sha256']) is not None:
        from .ingestion_model_schedule import schedule_gazette_model
        return schedule_gazette_model(db,repo,index,edition)
    prefix = 'gazette_vision:' + index['id'] + ':' + str(edition['generation']) + ':'
    active = db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",
                        (prefix + '%',)).fetchone()
    if active is not None:
        return
    accepted = repo._json_field(db, 'accepted_page.validation', 'accepted')
    # A newer verifier can recheck an already paid-for transcription without Qwen.
    from .vision_evidence import VERIFICATION_VERSION
    old_version = repo._json_field(db, 'previous.payload', 'verification_version')
    old_reason = repo._json_field(db, 'previous.validation', 'reason')
    old_accepted = repo._json_field(db, 'previous.validation', 'accepted')
    # External cache data must not make a PostgreSQL integer cast abort the sweep.
    version_guard = (old_version + " ~ '^[0-9]{1,3}$'" if hasattr(db, 'raw') else
                     "json_type(previous.payload, '$.verification_version')='integer'")
    safe_version = 'CASE WHEN ' + old_version + ' IS NULL THEN 1 WHEN ' + version_guard + ' THEN CAST(' + old_version + ' AS INTEGER) ELSE 2147483647 END'
    suffix = ':reverify:' + str(VERIFICATION_VERSION)
    json_type = (lambda field: "jsonb_typeof(previous.payload::jsonb -> '" + field + "')" if hasattr(db, 'raw')
                 else "json_type(previous.payload, '$." + field + "')")
    boolean_types = "('boolean')" if hasattr(db, 'raw') else "('true','false')"
    rejected_type = ("jsonb_typeof(previous.validation::jsonb -> 'accepted')='boolean'" if hasattr(db, 'raw')
                     else "json_type(previous.validation, '$.accepted')='false'")
    version_type = json_type('verification_version')
    text_value = repo._json_field(db, 'previous.payload', 'text')
    text_bytes = 'octet_length(' + text_value + ')' if hasattr(db, 'raw') else 'length(CAST(' + text_value + ' AS BLOB))'
    fields = ("(" + version_type + " IS NULL OR " + version_type + "='"
              + ('number' if hasattr(db, 'raw') else 'integer') + "') AND " + json_type('page') + "='" + ('number' if hasattr(db, 'raw') else 'integer') + "' AND "
              + repo._json_field(db, 'previous.payload', 'page') + '=CAST(p.page AS TEXT) AND '
              + json_type('text') + "='" + ('string' if hasattr(db, 'raw') else 'text') + "' AND "
              + json_type('model') + "='" + ('string' if hasattr(db, 'raw') else 'text') + "' AND "
              + json_type('uncertain') + ' IN ' + boolean_types + ' AND '
              + text_bytes + " BETWEEN 1 AND 524288 AND "
              + "length(" + repo._json_field(db, 'previous.payload', 'model') + ")>0 AND ("
              + json_type('repair_history') + " IS NULL OR " + json_type('repair_history') + "='array')")
    cached = db.execute('''SELECT p.page FROM gazette_index_pages p
        JOIN document_page_versions previous ON previous.digest=? AND previous.policy_version=?
        AND previous.page=p.page AND previous.stage='vision'
        WHERE p.index_id=? AND p.accepted=0 AND ''' + old_accepted + " IN ('false','0') AND " + old_reason
        + "='vision_not_independently_verified' AND " + rejected_type + ' AND ' + fields + " AND (" + safe_version + ")<? "
        + '''AND NOT EXISTS (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT) || ?)
        AND NOT EXISTS (SELECT 1 FROM document_page_versions accepted_page WHERE accepted_page.digest=previous.digest
            AND accepted_page.policy_version=previous.policy_version AND accepted_page.page=p.page AND ''' + accepted + " IN ('true','1')) "
        + 'ORDER BY p.page LIMIT 1', (edition['document']['sha256'], edition['native_policy_version'], index['id'],
                                    VERIFICATION_VERSION, prefix, suffix)).fetchone()
    if cached is not None:
        number = cached['page']
        payload = {'gazette_repair': {'index_id': index['id'], 'page': number}, 'index_id': index['id'],
                   'source_id': edition['source_id'], 'record_key': edition['record_key'],
                   'record_revision': edition['record_revision'], 'generation': edition['generation'],
                   'cached_reverify': VERIFICATION_VERSION, '_ingestion_fence': edition['_ingestion_fence']}
        return JobQueue(repo).enqueue('ingestion_gazette_vision', prefix + str(number) + suffix, payload, priority=-1, transaction=db)
    from .positional_url_evidence import PROOF_VERSION
    suffix = ':urlproof:' + str(PROOF_VERSION)
    url_reverified = repo._json_field(db, 'previous.payload', 'cached_url_reverified')
    url_guard = (url_reverified + " ~ '^[0-9]{1,3}$'" if hasattr(db, 'raw') else
                 "json_type(previous.payload, '$.cached_url_reverified')='integer'")
    safe_url_version = ('CASE WHEN ' + url_reverified + ' IS NULL THEN 0 WHEN ' + url_guard + ' THEN CAST('
                        + url_reverified + ' AS INTEGER) ELSE 2147483647 END')
    cached = db.execute('''SELECT p.page FROM gazette_index_pages p
        JOIN document_page_versions previous ON previous.digest=? AND previous.policy_version=?
        AND previous.page=p.page AND previous.stage='vision'
        WHERE p.index_id=? AND p.accepted=0 AND ''' + old_accepted + " IN ('false','0') AND " + old_reason
        + "='numeric_evidence_missing' AND " + rejected_type + ' AND ' + fields
        + " AND (" + safe_version + ")<=? AND (" + safe_url_version + ")<? "
        + '''AND NOT EXISTS (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT) || ?)
        AND NOT EXISTS (SELECT 1 FROM document_page_versions accepted_page WHERE accepted_page.digest=previous.digest
            AND accepted_page.policy_version=previous.policy_version AND accepted_page.page=p.page AND ''' + accepted + " IN ('true','1')) "
        + 'ORDER BY p.page LIMIT 1', (edition['document']['sha256'], edition['native_policy_version'], index['id'],
                                     VERIFICATION_VERSION, PROOF_VERSION, prefix, suffix)).fetchone()
    if cached is not None:
        number = cached['page']
        payload = {'gazette_repair': {'index_id': index['id'], 'page': number}, 'index_id': index['id'],
                   'source_id': edition['source_id'], 'record_key': edition['record_key'],
                   'record_revision': edition['record_revision'], 'generation': edition['generation'],
                   'cached_url_reverify': PROOF_VERSION, '_ingestion_fence': edition['_ingestion_fence']}
        return JobQueue(repo).enqueue('ingestion_gazette_vision', prefix + str(number) + suffix, payload, priority=-1, transaction=db)
    ocr_accepted = repo._json_field(db, 'v.validation', 'accepted')
    layout_accepted = repo._json_field(db, 'layout.validation', 'accepted')
    # The cached result is shared across indexes, while jobs belong to one index.
    reverified = repo._json_field(db, 'cached_vision.payload', 'cached_reverified')
    row = db.execute("""SELECT p.page FROM gazette_index_pages p JOIN document_page_versions v
        ON v.digest=? AND v.policy_version=? AND v.page=p.page AND v.stage='ocr'
        JOIN document_page_versions layout ON layout.digest=v.digest AND layout.policy_version=v.policy_version
        AND layout.page=p.page AND layout.stage='layout'
        WHERE p.index_id=? AND p.accepted=0 AND """ + ocr_accepted + """ IN ('false','0') AND """
        + layout_accepted + """ IN ('false','0') AND NOT EXISTS
          (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT)) AND NOT EXISTS
          (SELECT 1 FROM document_page_versions cached_vision WHERE cached_vision.digest=v.digest
           AND cached_vision.policy_version=v.policy_version AND cached_vision.page=p.page
           AND cached_vision.stage='vision' AND """ + reverified + """ IN ('true','1')) AND NOT EXISTS
          (SELECT 1 FROM document_page_versions accepted_page WHERE accepted_page.digest=v.digest
           AND accepted_page.policy_version=v.policy_version AND accepted_page.page=p.page AND """ + accepted + """ IN ('true','1'))
        ORDER BY p.page LIMIT 1""", (edition['document']['sha256'], edition['native_policy_version'], index['id'], prefix)).fetchone()
    if row is None:
        return
    number = row['page']
    payload = {'gazette_repair': {'index_id': index['id'], 'page': number}, 'index_id': index['id'],
               'source_id': edition['source_id'], 'record_key': edition['record_key'],
               'record_revision': edition['record_revision'], 'generation': edition['generation'],
               '_ingestion_fence': edition['_ingestion_fence']}
    return JobQueue(repo).enqueue('ingestion_gazette_vision', prefix + str(number), payload, transaction=db)


def recovered_edition(db, repo, index, edition):
    """Check that every page in a completed partial edition has a validated cache."""
    from .catalog_window import catalog_window
    if (index['state'] != 'partial' or edition['cursor'] is not None or edition.get('edition_date') is None
            or edition['edition_date'] < catalog_window()['from_date'] or type(edition.get('total_pages')) is not int):
        return False
    from .page_validation_readers import required_policy, selected_pages
    policy=required_policy(db,edition['document']['sha256'])
    if policy is not None:
        decisions=selected_pages(db,edition['document']['sha256'],policy,1,edition['total_pages'])
        from .ingestion_gazette_validation import indexed_valid_pages
        # Readable pages cannot repair ambiguous act boundaries by replaying unchanged evidence.
        return (len(decisions)==edition['total_pages'] and all(value['state']=='accepted' for value in decisions.values())
                and indexed_valid_pages(db,index,edition)!=edition['total_pages'])
    pages = db.execute('SELECT COUNT(*) AS total, SUM(CASE WHEN accepted=0 THEN 1 ELSE 0 END) AS rejected FROM gazette_index_pages WHERE index_id=?',
                       (index['id'],)).fetchone()
    if pages['total'] != edition['total_pages'] or not pages['rejected']:
        return False
    accepted = repo._json_field(db, 'v.validation', 'accepted')
    missing = db.execute("""SELECT 1 FROM gazette_index_pages p WHERE p.index_id=? AND p.accepted=0
        AND NOT EXISTS (SELECT 1 FROM document_page_versions v WHERE v.digest=? AND v.policy_version=?
            AND v.page=p.page AND """ + accepted + """ IN ('true','1')) LIMIT 1""",
        (index['id'], edition['document']['sha256'], edition['native_policy_version'])).fetchone()
    return missing is None


def replay_empty_edition(db, repo, index, edition, validation_trigger=False):
    """Replay only if no prior act evidence can need retraction."""
    if type(validation_trigger) is not bool:
        raise ValueError('Invalid validation replay trigger')
    if not validation_trigger and not recovered_edition(db, repo, index, edition):
        return False
    if validation_trigger:
        from .page_validation_replay_state import validation_stamp
        edition={**edition,'validation_replay':validation_stamp(db,edition['document']['sha256'])}
        if edition['validation_replay'] is None:
            return False
    # A peer can still be indexing and create acts after an empty-index check.
    # All peers must therefore use the group fence, even when no act exists yet.
    if db.execute('SELECT 1 FROM gazette_index_acts WHERE index_id=? LIMIT 1', (index['id'],)).fetchone() or db.execute(
        '''SELECT 1 FROM gazette_indexing peer JOIN gazette_index_lanes lane ON lane.index_id=peer.id
        WHERE peer.resource_key=? AND peer.raw_revision=? AND lane.source_id=? AND peer.id<>? LIMIT 1''',
        (index['resource_key'], index['raw_revision'], edition['source_id'], index['id'])).fetchone():
        return False
    from .ingestion_storage import encode
    db.execute('INSERT INTO gazette_index_contexts VALUES (?,?,?) ON CONFLICT DO NOTHING',
               (index['id'], edition['generation'], index['payload']))
    target = {**edition, 'generation': edition['generation'] + 1, 'cursor': 1,
              'act_cursor': {'open': None}, 'total_pages': None, 'gaps': 0, 'repair_replay_pending': True}
    db.execute("UPDATE gazette_indexing SET payload=?,state='ready' WHERE id=?", (encode(target), index['id']))
    return True


def _repair_context(db, job):
    repair = job['payload'].get('gazette_repair')
    if not isinstance(repair, dict) or type(repair.get('page')) is not int or repair['page'] < 1:
        raise ValueError('Invalid gazette page repair')
    prefix = 'gazette_vision:' if job['kind'] == 'ingestion_gazette_vision' else 'gazette_repair:'
    key = prefix + str(repair.get('index_id')) + ':' + str(job['payload'].get('generation')) + ':' + str(repair['page'])
    if 'cached_reverify' in job['payload']:
        from .vision_evidence import VERIFICATION_VERSION
        if job['kind'] != 'ingestion_gazette_vision' or job['payload']['cached_reverify'] != VERIFICATION_VERSION:
            raise ValueError('Invalid cached vision verification revision')
        key += ':reverify:' + str(VERIFICATION_VERSION)
    if 'cached_url_reverify' in job['payload']:
        from .positional_url_evidence import PROOF_VERSION
        if ('cached_reverify' in job['payload'] or job['kind'] != 'ingestion_gazette_vision'
                or type(job['payload']['cached_url_reverify']) is not int
                or job['payload']['cached_url_reverify'] != PROOF_VERSION):
            raise ValueError('Invalid cached URL proof revision')
        key += ':urlproof:' + str(PROOF_VERSION)
    if 'cached_validation' in job['payload']:
        from .page_validation_store import _hash
        if job['kind']!='ingestion_gazette_vision' or any(name in job['payload'] for name in ('cached_reverify','cached_url_reverify')):
            raise ValueError('Invalid cached validation task')
        key += ':validation:'+_hash(job['payload']['cached_validation'])
    if job['job_key'] != key or job['kind'] not in ('ingestion_layout', 'ingestion_ocr', 'ingestion_gazette_vision'):
        raise ValueError('Invalid gazette repair task identity')
    guard_routes(db, job['kind'], job['payload'])
    fake = {**job, 'kind': 'ingestion_gazette', 'job_key': 'gazette_index:' + repair['index_id']}
    row, payload = _index_context(db, fake)
    verify_lease(db, job)
    if 'cached_validation' in job['payload']:
        from .page_validation_readers import required_policy
        if required_policy(db,payload['document']['sha256'])!=job['payload']['cached_validation']:
            from .ingestion_routes import RouteChanged
            raise RouteChanged('Cached model validation policy changed')
    return row, payload, repair['page']


def repair_gazette_page(repo, job):
    """Run one independently supervised layout or OCR page turn."""
    from .page_validation_ingress import prepare_cpu_validation, handoff_cpu_pages
    validation_runtime=prepare_cpu_validation()
    with transaction(repo) as db:
        index, edition, page = _repair_context(db, job)
        from .page_validation_ingress import pin_cpu_policy
        validation_runtime=pin_cpu_policy(db,edition['document']['sha256'],validation_runtime)
    stage = 'layout' if job['kind'] == 'ingestion_layout' else 'ocr'
    document = edition['document']
    path = archived_pdf_path(document)
    subject_payload = {'index_id': index['id'], 'generation': edition['generation'], 'page': page, 'stage': stage}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, edition['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, stage, {'digest': document['sha256'], 'policy': edition['native_policy_version'],
                                                      'first': page, 'count': 1})
    except Exception:
        wait_subject(repo, subject, subject_payload, 'execution_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, disposition = None, 'waiting'
    try:
        output = run_controlled_process(repo, job, turn,
            [sys.executable, '-m', 'app.ingestion_cpu', path, stage, str(page), '1'])
        receipt = output['receipt']
        if receipt['reason'] not in ('finished', 'deadline'):
            raise ExtractionError('Gazette repair process did not finish')
        from .ingestion_extraction import _decode_batch
        batch = _decode_batch(repo, document['sha256'], {'stage': stage, 'first': page, 'count': 1}, output)
        if not batch['pages']:
            raise ExtractionError('Gazette repair made no page progress')
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            from .ingestion_page_plan import retain_page_batch
            retain_page_batch(db, document['sha256'], stage, batch)
            if validation_runtime is not None:
                handoff_cpu_pages(db,repo,document,current_edition,[{'stage':stage,'page':p} for p in batch['pages']],validation_runtime)
                db.execute("UPDATE worker_jobs SET state='succeeded',last_error='waiting_page_validation',lease_token=NULL,lease_until=NULL WHERE id=?",(job['id'],))
                disposition='finished'
                return Acknowledged('waiting_page_validation')
            stored = db.execute('SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage=? AND policy_version=?',
                                (document['sha256'], page, stage, edition['native_policy_version'])).fetchone()
            accepted = json.loads(stored['validation'])['accepted'] is True
            cached_ocr = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage='ocr' AND policy_version=?",
                                    (document['sha256'], page, edition['native_policy_version'])).fetchone() if stage == 'layout' else None
            if not accepted and stage == 'layout' and cached_ocr is None:
                state, kind, reason = 'queued', 'ingestion_ocr', 'layout_rejected_try_ocr'
            elif not accepted and stage == 'layout' and json.loads(cached_ocr['validation'])['accepted'] is True:
                accepted = True
                state, kind, reason = 'succeeded', job['kind'], 'repair_ready_for_safe_reindex'
            elif not accepted:
                state, kind, reason = 'succeeded', job['kind'], 'waiting_verified_vision_fallback'
            else:
                state, kind, reason = 'succeeded', job['kind'], 'repair_ready_for_safe_reindex'
            now = int(time.time())
            db.execute('''UPDATE worker_jobs SET state=?,kind=?,attempts=0,available_at=?,updated_at=?,last_error=?,
                lease_token=NULL,lease_until=NULL WHERE id=?''', (state, kind, now, now, reason, job['id']))
            if state == 'succeeded':
                schedule_page_repair(db, repo, current_index, current_edition)
                if not accepted:
                    schedule_vision_repair(db, repo, current_index, current_edition)
                else:
                    replay_empty_edition(db, repo, current_index, current_edition)
        disposition = 'finished'
        return Acknowledged(reason)
    except ExtractionError as error:
        # A watchdog failure is not evidence that the physical child has exited.
        dependency_failure = str(error).startswith(('CPU stage failed: cpu_dependency_unavailable:',
                                                    'CPU stage failed: cpu_file_or_model_unavailable:'))
        if (receipt is None or receipt.get('confirmed_exit') is not True
                or receipt.get('reason') != 'finished' or not dependency_failure):
            raise
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            now = int(time.time())
            from .ingestion_page_plan import retain_page_batch
            metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                                  (document['sha256'], edition['native_policy_version'])).fetchone()
            if metadata is None:
                raise ExtractionError('CPU failure has no verified physical page count') from error
            failed = {'page': page, 'text': '', 'validation': {'accepted': False, 'stage': stage,
                      'reason': 'cpu_extraction_failed'}}
            retain_page_batch(db, document['sha256'], stage, {'total_pages': metadata['total_pages'], 'pages': [failed]})
            if validation_runtime is not None:
                handoff_cpu_pages(db,repo,document,current_edition,[{'stage':stage,'page':failed}],validation_runtime)
                db.execute("UPDATE worker_jobs SET state='succeeded',last_error='waiting_page_validation',lease_token=NULL,lease_until=NULL WHERE id=?",(job['id'],))
                disposition='finished'
                return Acknowledged('waiting_page_validation')
            cached_ocr = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage='ocr' AND policy_version=?",
                                    (document['sha256'], page, edition['native_policy_version'])).fetchone() if stage == 'layout' else None
            stored = db.execute('SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage=? AND policy_version=?',
                                (document['sha256'], page, stage, edition['native_policy_version'])).fetchone()
            cache_accepted = json.loads(stored['validation'])['accepted'] is True or (cached_ocr is not None
                and json.loads(cached_ocr['validation'])['accepted'] is True)
            if cache_accepted:
                kind, state, reason = job['kind'], 'succeeded', 'repair_ready_for_safe_reindex'
            elif stage == 'layout' and cached_ocr is None:
                kind, state, reason = 'ingestion_ocr', 'queued', 'layout_unavailable_try_ocr'
            else:
                kind, state, reason = job['kind'], 'succeeded', 'ocr_unavailable_try_vision'
            db.execute("""UPDATE worker_jobs SET kind=?,state=?,attempts=0,available_at=?,updated_at=?,last_error=?,
                lease_token=NULL,lease_until=NULL WHERE id=?""", (kind, state, now, now, reason, job['id']))
            if state == 'succeeded':
                schedule_page_repair(db, repo, current_index, current_edition)
                if cache_accepted:
                    replay_empty_edition(db, repo, current_index, current_edition)
                else:
                    schedule_vision_repair(db, repo, current_index, current_edition)
        disposition = 'finished'
        return Acknowledged(reason)
    finally:
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'repair_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'repair_requires_revalidation')


def vision_gazette_page(repo, job):
    """Apply vision only after both CPU stages reject a page, without publishing acts."""
    if os.environ.get('DENTRO_PAGE_VALIDATION_MODE','current')=='current':
        from .ingestion_model_pages import current_gazette_model
        return current_gazette_model(repo,job,cached_only=any(k in job['payload'] for k in ('cached_reverify','cached_url_reverify','cached_validation')))
    if 'cached_reverify' in job['payload'] or 'cached_url_reverify' in job['payload']:
        return reverify_cached_vision(repo, job)
    from .document_stages import vision_stage
    from .document_quality import POLICY_VERSION, page_quality
    from .ingestion_page_plan import native_originals
    with transaction(repo) as db:
        index, edition, number = _repair_context(db, job)
        rows = db.execute("""SELECT stage,payload,validation FROM document_page_versions WHERE digest=?
            AND policy_version=? AND page=? AND stage IN ('native','layout','ocr') ORDER BY stage""",
            (edition['document']['sha256'], POLICY_VERSION, number)).fetchall()
        pinned_cpu = [dict(row) for row in rows]
        stages = {row['stage']: json.loads(row['validation'])['accepted'] for row in rows}
        if any(stages.values()):
            db.execute("UPDATE worker_jobs SET state='succeeded',last_error='repair_ready_for_safe_reindex',"
                       "lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
            schedule_vision_repair(db, repo, index, edition)
            replay_empty_edition(db, repo, index, edition)
            return Acknowledged('repair_ready_for_safe_reindex')
        cached = db.execute("""SELECT payload,validation FROM document_page_versions WHERE digest=?
            AND policy_version=? AND page=? AND stage='vision'""",
            (edition['document']['sha256'], POLICY_VERSION, number)).fetchone()
        cached_payload = json.loads(cached['payload']) if cached is not None else None
        if isinstance(cached_payload, dict) and cached_payload.get('cached_reverified') is True:
            cached_check = json.loads(cached['validation'])
            if not isinstance(cached_check, dict) or type(cached_check.get('accepted')) is not bool:
                raise ExtractionError('Cached vision verification result is invalid')
            accepted = cached_check['accepted']
            if accepted or not job['payload'].get('explicit_vision_retry'):
                reason = 'repair_ready_for_safe_reindex' if accepted else 'cached_vision_unverified'
                db.execute("UPDATE worker_jobs SET state=?,last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                           ('succeeded' if accepted else 'dead', reason, int(time.time()), job['id']))
                schedule_vision_repair(db, repo, index, edition)
                if accepted:
                    replay_empty_edition(db, repo, index, edition)
                return Acknowledged(reason)
        if not {'native', 'layout', 'ocr'}.issubset(stages):
            raise ExtractionError('Vision requires rejected CPU page evidence')
        if os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1' or not os.environ.get('DENTRO_VISION_URL'):
            reason = 'vision_disabled' if os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1' else 'vision_url_missing'
            now = int(time.time())
            db.execute("""UPDATE worker_jobs SET state='queued',available_at=?,updated_at=?,attempts=attempts-1,
                lease_token=NULL,lease_until=NULL,last_error=? WHERE id=?""", (now + 120, now, reason, job['id']))
            return Acknowledged('waiting_vision_dependency')
        originals = native_originals(db, edition['document']['sha256'], number, 1)
    parts = job['payload'].get('vision_parts', {}).get(str(number), 1)
    page = vision_stage(archived_pdf_path(edition['document']), number, parts=parts)
    check = page_quality(page, 'vision', originals.get(number))
    with transaction(repo) as db:
        current_index, current_edition, _ = _repair_context(db, job)
        if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
            raise ExtractionError('Gazette vision evidence changed')
        cpu_lock = ' FOR SHARE' if hasattr(db, 'raw') else ''
        current_cpu = db.execute("""SELECT stage,payload,validation FROM document_page_versions WHERE digest=?
            AND policy_version=? AND page=? AND stage IN ('native','layout','ocr') ORDER BY stage""" + cpu_lock,
            (edition['document']['sha256'], POLICY_VERSION, number)).fetchall()
        if [dict(row) for row in current_cpu] != pinned_cpu:
            raise ExtractionError('CPU evidence changed during gazette vision')
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        previous = db.execute("""SELECT payload,validation FROM document_page_versions WHERE digest=? AND page=?
            AND stage='vision' AND policy_version=?""" + suffix, (edition['document']['sha256'], number, POLICY_VERSION)).fetchone()
        if previous is not None and json.loads(previous['validation'])['accepted'] is False:
            old_page = json.loads(previous['payload'])
            history = old_page.pop('repair_history', [])
            if not isinstance(history, list):
                raise ValueError('Invalid vision repair history')
            page = {**page, 'repair_history': [*history, {'payload': old_page, 'validation': json.loads(previous['validation'])}]}
        accepted = repo._json_field(db, 'document_page_versions.validation', 'accepted')
        db.execute("""INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?) ON CONFLICT(digest,page,stage,policy_version)
            DO UPDATE SET payload=excluded.payload,validation=excluded.validation,created_at=excluded.created_at WHERE """
            + accepted + " IN ('false','0')", (edition['document']['sha256'], number, 'vision', POLICY_VERSION,
             json.dumps(page, ensure_ascii=False), json.dumps(check), int(time.time())))
        stored = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage='vision' AND policy_version=?",
                            (edition['document']['sha256'], number, POLICY_VERSION)).fetchone()
        accepted_now = json.loads(stored['validation'])['accepted'] is True
        reason = 'repair_ready_for_safe_reindex' if accepted_now else 'vision_unverified'
        db.execute("UPDATE worker_jobs SET state=?,last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   ('succeeded' if accepted_now else 'dead', reason, int(time.time()), job['id']))
        schedule_vision_repair(db, repo, current_index, current_edition)
        if accepted_now:
            replay_empty_edition(db, repo, current_index, current_edition)
    return Acknowledged(reason)


def reverify_cached_vision(repo, job):
    """Recheck retained rejected model text with one fenced CPU turn and no model call."""
    if os.environ.get('DENTRO_PAGE_VALIDATION_MODE','current')=='current':
        from .ingestion_model_pages import current_gazette_model
        return current_gazette_model(repo,job,cached_only=True)
    from .document_quality import POLICY_VERSION
    from .ingestion_page_plan import native_originals
    from .vision_evidence import VERIFICATION_VERSION
    from .positional_url_evidence import PROOF_VERSION
    url_retry = 'cached_url_reverify' in job['payload']
    with transaction(repo) as db:
        index, edition, number = _repair_context(db, job)
        rows = db.execute("""SELECT stage,payload,validation FROM document_page_versions WHERE digest=?
            AND policy_version=? AND page=? ORDER BY stage""", (edition['document']['sha256'], POLICY_VERSION, number)).fetchall()
        pinned = [dict(row) for row in rows]
        versions = {row['stage']: row for row in pinned}
        if 'vision' not in versions or 'native' not in versions:
            raise ExtractionError('Cached vision verification requires prior text and native evidence')
        if any(json.loads(row['validation']).get('accepted') is True for row in pinned):
            db.execute("UPDATE worker_jobs SET state='succeeded',last_error='repair_ready_for_safe_reindex',"
                       "lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
            schedule_vision_repair(db, repo, index, edition)
            replay_empty_edition(db, repo, index, edition)
            return Acknowledged('repair_ready_for_safe_reindex')
        previous = json.loads(versions['vision']['payload'])
        prior_check = json.loads(versions['vision']['validation'])
        if (isinstance(previous, dict) and isinstance(prior_check, dict)
                and (url_retry and type(previous.get('cached_url_reverified')) is int
                     and previous['cached_url_reverified'] >= PROOF_VERSION
                     or not url_retry and previous.get('cached_reverified') is True
                     and previous.get('verification_version') == VERIFICATION_VERSION)
                and prior_check.get('accepted') is False):
            db.execute("UPDATE worker_jobs SET state='dead',last_error='cached_vision_unverified',"
                       "lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
            schedule_vision_repair(db, repo, index, edition)
            return Acknowledged('cached_vision_unverified')
        if (not isinstance(previous, dict) or not isinstance(prior_check, dict)
                or type(previous.get('page')) is not int or previous['page'] != number
                or not isinstance(previous.get('text'), str) or not previous['text'] or len(previous['text'].encode()) > 512 * 1024
                or type(previous.get('uncertain')) is not bool or not isinstance(previous.get('model'), str) or not previous['model']
                or prior_check.get('accepted') is not False
                or prior_check.get('reason') != ('numeric_evidence_missing' if url_retry else 'vision_not_independently_verified')
                or type(previous.get('verification_version', 1)) is not int
                or previous.get('verification_version', 1) > VERIFICATION_VERSION
                or not url_retry and previous.get('verification_version', 1) == VERIFICATION_VERSION):
            raise ExtractionError('Cached vision verification input is not eligible')
        native = native_originals(db, edition['document']['sha256'], number, 1).get(number)
    path = archived_pdf_path(edition['document'])
    subject_payload = {'index_id': index['id'], 'generation': edition['generation'], 'page': number,
                       'verification_version': VERIFICATION_VERSION}
    if url_retry:
        subject_payload['url_proof_version'] = PROOF_VERSION
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, edition['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'classification', {'digest': edition['document']['sha256'],
            'first': number, 'count': 1, 'verification_version': VERIFICATION_VERSION,
            'cached_payload': identity(previous)})
    except Exception:
        wait_subject(repo, subject, subject_payload, 'execution_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, completed = None, False
    try:
        with tempfile.TemporaryDirectory(prefix='dentro-vision-reverify-') as directory:
            payload_path = os.path.join(directory, 'input.json')
            descriptor = os.open(payload_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                saved = {'page': previous, 'native': native}
                if url_retry:
                    saved['digest'] = edition['document']['sha256']
                json.dump(saved, output, ensure_ascii=False)
            result = run_controlled_process(repo, job, turn,
                [sys.executable, '-m', 'app.ingestion_vision_reverify_cpu', path, payload_path])
        receipt = result['receipt']
        if receipt.get('reason') != 'finished' or result.get('complete') is not True:
            raise ExtractionError('Cached vision verification did not finish')
        try:
            answer = json.loads(result['output'])
            page, check = answer['page'], answer['validation']
            if (not isinstance(page, dict) or not isinstance(check, dict) or page.get('page') != number
                    or page.get('text') != previous.get('text') or page.get('model') != previous.get('model')
                    or page.get('verification_version') != VERIFICATION_VERSION or type(check.get('accepted')) is not bool
                    or type(page.get('independent_verification')) is not bool
                    or check['accepted'] and (page['independent_verification'] is not True or url_retry)):
                raise ValueError('Unexpected cached vision verification result')
        except (ValueError, TypeError, KeyError) as error:
            raise ExtractionError('Invalid cached vision verification result') from error
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Cached vision verification evidence changed')
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            current = db.execute("""SELECT stage,payload,validation FROM document_page_versions WHERE digest=?
                AND policy_version=? AND page=? ORDER BY stage""" + suffix,
                (edition['document']['sha256'], POLICY_VERSION, number)).fetchall()
            if [dict(row) for row in current] != pinned:
                raise ExtractionError('Cached page evidence changed during verification')
            prior = dict(previous)
            history = prior.pop('repair_history', [])
            if not isinstance(history, list):
                raise ValueError('Invalid cached vision history')
            page['cached_reverified'] = True
            if url_retry:
                page['cached_url_reverified'] = PROOF_VERSION
            page['repair_history'] = [*history, {'payload': prior, 'validation': prior_check}]
            db.execute("""UPDATE document_page_versions SET payload=?,validation=?,created_at=? WHERE digest=?
                AND page=? AND stage='vision' AND policy_version=?""", (json.dumps(page, ensure_ascii=False),
                json.dumps(check), int(time.time()), edition['document']['sha256'], number, POLICY_VERSION))
            reason = 'repair_ready_for_safe_reindex' if check['accepted'] else 'cached_vision_unverified'
            db.execute("UPDATE worker_jobs SET state=?,last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       ('succeeded' if check['accepted'] else 'dead', reason, int(time.time()), job['id']))
            schedule_vision_repair(db, repo, current_index, current_edition)
            if check['accepted']:
                replay_empty_edition(db, repo, current_index, current_edition)
        completed = True
        return Acknowledged(reason)
    finally:
        if receipt is not None:
            finish_turn(repo, turn, 'finished' if completed else 'waiting', None if completed else 'reverify_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, 'waiting', 'reverify_requires_revalidation')
