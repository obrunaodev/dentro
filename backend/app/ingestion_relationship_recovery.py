"""Recover structural link evidence from original archives in a supervised CPU turn."""
import hashlib
import json
import sys
import time

from collectors.archive import read_public_archive
from collectors.banks import normalized
from collectors.sources import LIMIT
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_record_context import record_context, require_record_context
from .ingestion_recovery_budget import POLICY, reserve_recovery
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .pdf_text import ExtractionError


def needs_relationship_recovery(inspection):
    """Select legacy final-act links whose adjacent-paragraph evidence has never been recovered."""
    if not isinstance(inspection, dict):
        return False
    candidates = [link for link in inspection.get('links', []) if 'homolog' in normalized(link['title'])]
    return (inspection.get('relationship_recovery_policy') != POLICY and bool(candidates)
            and not any('adjacent_paragraph' in link for link in candidates))


def request_relationship_recovery(db, repo, context, fence):
    """Queue one archive-only recovery per unchanged inspection, policy and route ownership."""
    if not isinstance(context, dict) or not isinstance(fence, dict):
        raise ValueError('Invalid relationship recovery request')
    inspection = context.get('inspection')
    if not needs_relationship_recovery(inspection):
        return None
    pinned = {'inspection': identity(inspection), 'policy': POLICY}
    payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'record_revision': context['record_revision'], 'inspection_purpose': 'container',
        '_ingestion_fence': fence, 'relationship_recovery': pinned}
    key = 'relationship-recovery:' + identity(payload)
    previous = db.execute('SELECT id,state,last_error FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
    if previous is not None:
        # Successful archive resolution now is new evidence after a recorded missing/corrupt archive.
        # Keep the dead job and allow one restoration episode under the same spent allowance.
        if (previous['state'] != 'dead' or not isinstance(previous['last_error'], str)
                or not previous['last_error'].startswith('ArchiveEvidenceUnavailable:')):
            return None
        key += ':archive-restored'
        if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is not None:
            return None
        payload['archive_restoration_of'] = previous['id']
    return JobQueue(repo).enqueue('ingestion_inspection_cpu', key, payload, max_attempts=2, transaction=db)


def recover_relationships(repo, job):
    """Extend a current inspection with replayed link context while preserving its opening proof."""
    context = record_context(repo, job)
    inspection = context['inspection']
    pinned = job['payload']['relationship_recovery']
    if pinned != {'inspection': identity(inspection), 'policy': POLICY}:
        raise RouteChanged('Archived relationship recovery input changed')
    subject = ready_subject(repo, 'inspection', identity(pinned | {'source': context['source_id'],
        'record': context['record_key']}), pinned, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'inspection', pinned, max_seconds=10)
    except Exception:
        wait_subject(repo, subject, pinned, 'relationship_recovery_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, section_path, disposition = None, None, 'waiting'
    try:
        if not reserve_recovery(repo, job, context, seconds=turn['seconds']):
            disposition = 'finished'
            return _complete(repo, job, context, None, 'relationship_recovery_budget_exhausted')
        command, section_path = _command(context, inspection, turn)
        output = run_controlled_process(repo, job, turn, command)
        receipt = output['receipt']
        if not output['complete']:
            raise ExtractionError('Archived relationship recovery could not complete its CPU turn')
        result = json.loads(output['output'])
        content = result['content'] if 'lead_pdf' in inspection else result
        updated = _recovered_inspection(inspection, content)
        disposition = 'finished'
        return _complete(repo, job, context, updated, 'relationships_recovered')
    finally:
        from .ingestion_lead_inspection import _finish_section_input
        _finish_section_input(section_path, receipt)
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'relationship_recovery_retry')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'relationship_recovery_retry')


def _command(context, inspection, turn):
    path, _ = read_public_archive(inspection['archive_key'], inspection['sha256'], LIMIT)
    lead = 'lead_pdf' in inspection
    command = [sys.executable, '-m', 'app.ingestion_lead_links' if lead else 'app.ingestion_inspection_cpu',
        str(path), inspection['url'], json.dumps(inspection['selector']), json.dumps(inspection['encoding_evidence'])]
    section_path = None
    if lead:
        from .ingestion_lead_inspection import _lead_scope, _write_section_input
        section = _lead_scope(context, inspection)
        if section is not None:
            body = encode(section).encode()
            section_path = _write_section_input(turn, body)
            command.extend(['--section-file', str(section_path), hashlib.sha256(body).hexdigest()])
    return command, section_path


def _recovered_inspection(inspection, content):
    if (not isinstance(content, dict) or not isinstance(content.get('links'), list)
            or len(content['links']) > 512 or any(not isinstance(link, dict) for link in content['links'])
            or content.get('encoding_evidence') != inspection['encoding_evidence']):
        raise ValueError('Invalid recovered relationship evidence')
    original = inspection['html_content'] if 'lead_pdf' in inspection else inspection
    # Recovery adds structural context only; it cannot replace the original identity or links.
    strip = lambda link: {key: value for key, value in link.items() if key != 'adjacent_paragraph'}
    if (content.get('text') != original['text'] or content.get('headings') != original['headings']
            or [strip(link) for link in content['links']] != [strip(link) for link in original['links']]):
        raise RouteChanged('Recovered archive changes the original inspected content')
    updated = {**inspection, 'links': content['links'], 'relationship_recovery_policy': POLICY}
    if 'lead_pdf' in inspection:
        updated['html_content'] = {**inspection['html_content'], 'links': content['links']}
    return updated


def _complete(repo, job, context, updated, reason):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        verify_lease(db, job)
        if updated is not None:
            db.execute('''UPDATE ingestion_inspection_evidence SET payload=?,updated_at=? WHERE source_id=?
                AND record_key=? AND record_revision=? AND state='verified' ''',
                (encode(updated), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
        db.execute("UPDATE worker_jobs SET state='succeeded',last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (None if updated is not None else reason, int(time.time()), job['id']))
    return Acknowledged(reason)
