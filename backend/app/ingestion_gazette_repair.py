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
            AND v.page=p.page AND """ + accepted + """ IN ('true','1')) ORDER BY p.page LIMIT 1""",
        (index['id'], prefix, edition['document']['sha256'], edition['native_policy_version'])).fetchone()
    if row is None:
        return
    number = row['page']
    payload = {'gazette_repair': {'index_id': index['id'], 'page': number},
               'index_id': index['id'], 'source_id': edition['source_id'], 'record_key': edition['record_key'],
               'record_revision': edition['record_revision'], 'generation': edition['generation'],
               '_ingestion_fence': edition['_ingestion_fence']}
    return JobQueue(repo).enqueue('ingestion_layout', prefix + str(number), payload, transaction=db)



def schedule_vision_repair(db, repo, index, edition):
    """Bound pending model work separately so CPU repair does not wait for the GPU."""
    prefix = 'gazette_vision:' + index['id'] + ':' + str(edition['generation']) + ':'
    active = db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",
                        (prefix + '%',)).fetchone()
    if active is not None:
        return
    accepted = repo._json_field(db, 'accepted_page.validation', 'accepted')
    rows = db.execute("""SELECT p.page,v.validation FROM gazette_index_pages p JOIN document_page_versions v
        ON v.digest=? AND v.policy_version=? AND v.page=p.page AND v.stage='ocr'
        WHERE p.index_id=? AND p.accepted=0 AND NOT EXISTS
          (SELECT 1 FROM worker_jobs j WHERE j.job_key=? || CAST(p.page AS TEXT)) AND NOT EXISTS
          (SELECT 1 FROM document_page_versions accepted_page WHERE accepted_page.digest=v.digest
           AND accepted_page.policy_version=v.policy_version AND accepted_page.page=p.page AND """ + accepted + """ IN ('true','1'))
        ORDER BY p.page""", (edition['document']['sha256'], edition['native_policy_version'], index['id'], prefix)).fetchall()
    for row in rows:
        if json.loads(row['validation']).get('accepted') is not False:
            continue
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
            if current_edition != edition or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            from .ingestion_page_plan import retain_page_batch
            retain_page_batch(db, document['sha256'], stage, batch)
            accepted = batch['pages'][0]['validation']['accepted']
            if not accepted and stage == 'layout':
                state, kind, reason = 'queued', 'ingestion_ocr', 'layout_rejected_try_ocr'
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
        with transaction(repo) as db:
            current_index, current_edition, _ = _repair_context(db, job)
            if current_edition != edition or current_index['raw_revision'] != index['raw_revision']:
                raise ExtractionError('Gazette repair evidence changed')
            now = int(time.time())
            if stage == 'layout':
                kind, state, reason = 'ingestion_ocr', 'queued', 'layout_unavailable_try_ocr'
            else:
                from .ingestion_page_plan import retain_page_batch
                metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                                      (document['sha256'], edition['native_policy_version'])).fetchone()
                if metadata is None:
                    raise ExtractionError('OCR failure has no verified physical page count') from error
                failed = {'page': page, 'text': '', 'validation': {'accepted': False, 'stage': 'ocr',
                          'reason': 'cpu_extraction_failed'}}
                retain_page_batch(db, document['sha256'], 'ocr', {'total_pages': metadata['total_pages'], 'pages': [failed]})
                kind, state, reason = job['kind'], 'succeeded', 'ocr_unavailable_try_vision'
            db.execute("""UPDATE worker_jobs SET kind=?,state=?,attempts=0,available_at=?,updated_at=?,last_error=?,
                lease_token=NULL,lease_until=NULL WHERE id=?""", (kind, state, now, now, reason, job['id']))
            if stage == 'ocr':
                schedule_page_repair(db, repo, current_index, current_edition)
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
    if os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1':
        JobQueue(repo).defer(job, 'vision_disabled', delay=120)
        return Acknowledged('waiting_vision_dependency')
    with transaction(repo) as db:
        index, edition, number = _repair_context(db, job)
        rows = db.execute("""SELECT stage,validation FROM document_page_versions WHERE digest=?
            AND policy_version=? AND page=? AND stage IN ('native','layout','ocr')""",
            (edition['document']['sha256'], POLICY_VERSION, number)).fetchall()
        stages = {row['stage']: json.loads(row['validation'])['accepted'] for row in rows}
        if 'native' not in stages or 'ocr' not in stages or any(stages.values()):
            raise ExtractionError('Vision requires rejected CPU page evidence')
        originals = native_originals(db, edition['document']['sha256'], number, 1)
    parts = job['payload'].get('vision_parts', {}).get(str(number), 1)
    page = vision_stage(archived_pdf_path(edition['document']), number, parts=parts)
    check = page_quality(page, 'vision', originals.get(number))
    with transaction(repo) as db:
        current_index, current_edition, _ = _repair_context(db, job)
        if current_edition != edition or current_index['raw_revision'] != index['raw_revision']:
            raise ExtractionError('Gazette vision evidence changed')
        db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (edition['document']['sha256'], number, 'vision', POLICY_VERSION,
             json.dumps(page, ensure_ascii=False), json.dumps(check), int(time.time())))
        reason = 'repair_ready_for_safe_reindex' if check['accepted'] else 'vision_unverified'
        db.execute("UPDATE worker_jobs SET state='succeeded',last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (reason, int(time.time()), job['id']))
        schedule_vision_repair(db, repo, current_index, current_edition)
        if check['accepted']:
            replay_empty_edition(db, repo, current_index, current_edition)
    return Acknowledged(reason)
