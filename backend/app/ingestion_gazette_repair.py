"""Repair rejected gazette pages without changing already indexed act boundaries."""
import json
import os
import time
import sys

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
    prefix = 'gazette_vision:' + index['id'] + ':' + str(edition['generation']) + ':'
    active = db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",
                        (prefix + '%',)).fetchone()
    if active is not None:
        return
    accepted = repo._json_field(db, 'accepted_page.validation', 'accepted')
    ocr_accepted = repo._json_field(db, 'v.validation', 'accepted')
    layout_accepted = repo._json_field(db, 'layout.validation', 'accepted')
    row = db.execute("""SELECT p.page FROM gazette_index_pages p JOIN document_page_versions v
        ON v.digest=? AND v.policy_version=? AND v.page=p.page AND v.stage='ocr'
        JOIN document_page_versions layout ON layout.digest=v.digest AND layout.policy_version=v.policy_version
        AND layout.page=p.page AND layout.stage='layout'
        WHERE p.index_id=? AND p.accepted=0 AND """ + ocr_accepted + """ IN ('false','0') AND """
        + layout_accepted + """ IN ('false','0') AND NOT EXISTS
          (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT)) AND NOT EXISTS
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


def replay_empty_edition(db, repo, index, edition):
    """Replay a finished, fully recovered edition only when it created no prior acts."""
    from .catalog_window import catalog_window
    if (index['state'] != 'partial' or edition['cursor'] is not None or edition.get('edition_date') is None
            or edition['edition_date'] < catalog_window()['from_date'] or type(edition.get('total_pages')) is not int):
        return False
    if db.execute('SELECT 1 FROM gazette_index_acts WHERE index_id=? LIMIT 1', (index['id'],)).fetchone():
        return False
    pages = db.execute('SELECT COUNT(*) AS total, SUM(CASE WHEN accepted=0 THEN 1 ELSE 0 END) AS rejected FROM gazette_index_pages WHERE index_id=?',
                       (index['id'],)).fetchone()
    if pages['total'] != edition['total_pages'] or not pages['rejected']:
        return False
    accepted = repo._json_field(db, 'v.validation', 'accepted')
    missing = db.execute("""SELECT 1 FROM gazette_index_pages p WHERE p.index_id=? AND p.accepted=0
        AND NOT EXISTS (SELECT 1 FROM document_page_versions v WHERE v.digest=? AND v.policy_version=?
            AND v.page=p.page AND """ + accepted + """ IN ('true','1')) LIMIT 1""",
        (index['id'], edition['document']['sha256'], edition['native_policy_version'])).fetchone()
    if missing is not None:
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
    if job['job_key'] != key or job['kind'] not in ('ingestion_layout', 'ingestion_ocr', 'ingestion_gazette_vision'):
        raise ValueError('Invalid gazette repair task identity')
    guard_routes(db, job['kind'], job['payload'])
    fake = {**job, 'kind': 'ingestion_gazette', 'job_key': 'gazette_index:' + repair['index_id']}
    row, payload = _index_context(db, fake)
    verify_lease(db, job)
    return row, payload, repair['page']


def repair_gazette_page(repo, job):
    """Run one independently supervised layout or OCR page turn."""
    with transaction(repo) as db:
        index, edition, page = _repair_context(db, job)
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
    receipt, disposition, stage_failure = None, 'waiting', True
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
        # Database and evidence failures must never masquerade as failed extraction.
        stage_failure = False
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            from .ingestion_page_plan import retain_page_batch
            retain_page_batch(db, document['sha256'], stage, batch)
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
        if not stage_failure or receipt is None or receipt.get('confirmed_exit') is not True:
            raise
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition['document'] != edition['document'] or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            attempts = db.execute('SELECT attempts,max_attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            if not dependency_failure and attempts['attempts'] < attempts['max_attempts']:
                raise
            if receipt.get('reason') not in ('finished', 'deadline'):
                raise
            now = int(time.time())
            from .ingestion_page_plan import retain_page_batch
            metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                                  (document['sha256'], edition['native_policy_version'])).fetchone()
            if metadata is None:
                raise ExtractionError('CPU failure has no verified physical page count') from error
            failed = {'page': page, 'text': '', 'validation': {'accepted': False, 'stage': stage,
                      'reason': 'cpu_extraction_failed' if dependency_failure else 'cpu_retry_budget_exhausted',
                      'error': str(error)[:400], 'attempts': attempts['attempts'],
                      'exit_reason': receipt['reason']}}
            retain_page_batch(db, document['sha256'], stage, {'total_pages': metadata['total_pages'], 'pages': [failed]})
            cached_ocr = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage='ocr' AND policy_version=?",
                                    (document['sha256'], page, edition['native_policy_version'])).fetchone() if stage == 'layout' else None
            stored = db.execute('SELECT validation FROM document_page_versions WHERE digest=? AND page=? AND stage=? AND policy_version=?',
                                (document['sha256'], page, stage, edition['native_policy_version'])).fetchone()
            cache_accepted = json.loads(stored['validation'])['accepted'] is True or (cached_ocr is not None
                and json.loads(cached_ocr['validation'])['accepted'] is True)
            if cache_accepted:
                kind, state, reason = job['kind'], 'succeeded', 'repair_ready_for_safe_reindex'
            elif stage == 'layout' and cached_ocr is None:
                kind, state, reason = 'ingestion_ocr', 'queued', ('layout_unavailable_try_ocr' if dependency_failure
                                                   else 'layout_retry_budget_exhausted_try_ocr')
            else:
                kind, state, reason = job['kind'], 'succeeded', ('ocr_unavailable_try_vision' if dependency_failure
                                                     else 'cpu_retry_budget_exhausted_try_vision')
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
