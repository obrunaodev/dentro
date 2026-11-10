"""Run cached page validation under the existing supervised CPU admission pool."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_pdf import archived_pdf_path
from .ingestion_storage import transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from collectors.archive import ArchiveEvidenceUnavailable
from .page_validation_jobs import commit_validation
from .page_validation_store import _decode_decimals
from .pdf_text import ExtractionError


def require_validator(db):
    """Refuse authoritative writes from an unrestricted or non-validator PostgreSQL login."""
    if not hasattr(db, 'raw'):
        return
    row = db.execute('''SELECT r.rolsuper,r.rolcreaterole,
        pg_has_role(current_user,to_regrole('dentro_page_validator'),'member') AS validator,
        has_table_privilege(current_user,'page_validation_decisions','UPDATE,DELETE,TRUNCATE') AS mutable
        FROM pg_roles r WHERE r.rolname=current_user''').fetchone()
    if row['rolsuper'] or row['rolcreaterole'] or row['mutable'] or not row['validator']:
        raise PermissionError('A restricted page-validator database login is required')


def _pin_validation(repo, job, policy_id):
    with transaction(repo) as db:
        require_validator(db)
        verify_lease(db, job)
        row = db.execute('SELECT * FROM page_validation_requests WHERE id=?',
                         (job['payload']['request_id'],)).fetchone()
        if row is None:
            raise ValueError('Missing validation request')
        if row['policy_id'] != policy_id:
            raise ValueError('Validation worker policy does not match request')
        expected = dict(row)
        snapshot = json.loads(row['snapshot'])['input']
        candidate = db.execute('SELECT payload,stage FROM page_validation_candidates WHERE id=?', (row['candidate_id'],)).fetchone()
        native = db.execute('SELECT payload FROM page_validation_candidates WHERE id=?', (snapshot['native_candidate_id'],)).fetchone()
        if candidate is None or native is None:
            raise ValueError('Missing immutable validation evidence')
        content = _decode_decimals(json.loads(candidate['payload']))
        original = _decode_decimals(json.loads(native['payload']))
    return expected, snapshot, content, original, candidate['stage']


def _decode_proposal(raw,stage):
    proposal = json.loads(raw)
    if not isinstance(proposal, dict):
        raise ExtractionError('Malformed validation proposal')
    if proposal.get('outcome') not in ('accepted', 'rejected', 'unresolved') or not isinstance(proposal.get('reason'), str):
        raise ExtractionError('Malformed validation proposal')
    if proposal['outcome'] == 'accepted' and stage == 'native' and not isinstance(proposal.get('native_verification'),dict):
        raise ExtractionError('Accepted native proposal has no parser evidence')
    if proposal['outcome'] == 'accepted' and stage != 'native' and (not isinstance(proposal.get('independent_ocr'), dict)
            or not isinstance(proposal.get('verification'), dict) or proposal['verification'].get('accepted') is not True):
        raise ExtractionError('Accepted proposal has no independent evidence')
    return proposal


def run_page_validation(repo, job):
    """Validate one pinned retained page without calling an inference model."""
    from .page_validation_policy import runtime_policy_fields
    from .ingestion_storage import identity
    try:
        revision, options, dependency_revision = runtime_policy_fields()
    except FileNotFoundError:
        JobQueue(repo).defer(job, 'Validation tools unavailable', delay=120)
        return Acknowledged('waiting_dependency')
    policy_id = identity({'domain':'dentro.page-policy.v1','validator_revision':revision,
                          'options_sha256':options,'dependency_contract_revision':dependency_revision})
    expected, snapshot, content, original, stage = _pin_validation(repo, job, policy_id)
    try:
        archive_path = archived_pdf_path(snapshot['document'])
    except ArchiveEvidenceUnavailable:
        JobQueue(repo).defer(job, 'Validation archive unavailable', delay=120)
        return Acknowledged('waiting_dependency')
    subject = ready_subject(repo, 'inspection', expected['id'], expected, job['payload']['source_id'], wake_dependency=True)
    turn = admit_turn(repo, job, subject, 'classification', {'request_id': expected['id'], 'first': content['page'], 'count': 1})
    if not turn['admitted']:
        return Acknowledged('deferred')
    return _run_admitted_validation(repo, job, turn, archive_path, expected, snapshot, content, original, stage)


def _run_admitted_validation(repo, job, turn, archive_path, expected, snapshot, content, original, stage):
    exited = False
    completed = False
    try:
        with tempfile.TemporaryDirectory(prefix='dentro-validation-') as folder:
            request = Path(folder) / 'input.json'
            request.write_text(json.dumps({'digest': snapshot['document']['sha256'], 'candidate': content, 'native': original,'stage':stage}), encoding='utf-8')
            os.chmod(request, 0o600)
            output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.page_validation_cpu',
                archive_path, str(request)])
        exited = output['receipt']['confirmed_exit'] is True
        if not exited or output['receipt']['reason'] != 'finished' or output.get('complete') is not True:
            raise ExtractionError('Validation child did not finish')
        proposal = _decode_proposal(output['output'],stage)
        # Completed OCR disagreement is page evidence; unavailable OCR remains a dependency wait.
        if (proposal['outcome']=='unresolved' and proposal['reason']=='independent_ocr_not_verified'
                and not isinstance(proposal.get('independent_ocr'),dict)):
            with transaction(repo) as db:
                verify_lease(db, job)
                db.execute("UPDATE worker_jobs SET state='queued',available_at=?,attempts=attempts-1,lease_token=NULL,lease_until=NULL WHERE id=?", (int(time.time()) + 120, job['id']))
            return Acknowledged('waiting_dependency')
        result = commit_validation(repo, job, expected, proposal,
            [{'role': 'native', 'ordinal': 0, 'kind': 'candidate', 'id': snapshot['native_candidate_id']}])
        completed = True
        return result
    finally:
        if exited:
            finish_turn(repo, turn, 'finished' if completed else 'waiting', None if completed else 'validation_pending')
        else:
            abandon_unlaunched_turn(repo, job, turn, 'waiting', 'validation_pending')
