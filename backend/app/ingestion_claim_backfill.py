"""Backfill claims from current, already archived institutional pages."""
import json
import sys
import time

from collectors.archive import read_public_archive
from collectors.sources import LIMIT
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_authorization_claims import retain_authorization_claims
from .ingestion_authorization_quantity import CLAIM_POLICY
from .ingestion_controlled_process import run_controlled_process
from .ingestion_encoding_context import current_inspection
from .ingestion_record_context import evidence_context, record_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def dispatch_claim_backfills(repo, sources, limit=20):
    """Queue bounded archive-only work for current pages predating claim extraction."""
    if not isinstance(sources, (list, tuple, set)) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid authorization claim backfill scope')
    sources = sorted({identifier(source) for source in sources})
    if not sources:
        return []
    jobs = []
    for row in _backfill_candidates(repo, sources, limit):
        if not isinstance(row['sha256'], str) or len(row['sha256']) != 64:
            continue
        try:
            context = evidence_context(repo, row['source_id'], row['record_key'], row['revision'])
            if context['publisher']['kind'] != 'institution':
                continue
            with transaction(repo) as db:
                require_record_context(db, context)
                fence = capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
                current = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
                    WHERE source_id=? AND record_key=? AND record_revision=?''',
                    (row['source_id'], row['record_key'], row['revision'])).fetchone()
                if current is None or current['state'] not in ('verified', 'incomplete'):
                    continue
                inspection = json.loads(current['payload'])
                if not isinstance(inspection, dict) or inspection.get('sha256') != row['sha256']:
                    continue
                fingerprint = identity(inspection)
                key = 'claim-backfill:' + identity({'source': row['source_id'], 'record': row['record_key'],
                    'revision': row['revision'], 'sha256': row['sha256'], 'inspection': fingerprint,
                    'policy': CLAIM_POLICY, 'fence': fence})
                if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is not None:
                    continue
                job = JobQueue(repo).enqueue('ingestion_inspection_cpu', key, {'source_id': row['source_id'],
                    'record_key': row['record_key'], 'record_revision': row['revision'],
                    'authorization_claim_backfill': {'sha256': row['sha256'], 'inspection': fingerprint,
                                                     'policy': CLAIM_POLICY}, '_ingestion_fence': fence}, transaction=db)
                if job is not None:
                    jobs.append(job)
        except (RouteChanged, ValueError, KeyError, OSError):
            continue
    return jobs


def _backfill_candidates(repo, sources, limit):
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('authorization_claims','[\"\",\"\"]',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        after = json.loads(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='authorization_claims'" + suffix).fetchone()[0])
        digest = repo._json_field(db, 'inspection.payload', 'sha256')
        quantities = repo._json_field(db, 'inspection.payload', 'authorization_quantities')
        claim_policy = repo._json_field(db, 'inspection.payload', 'authorization_claim_policy')
        publisher_role = repo._json_field(db, 'channel.payload', 'role')
        clauses = ['record.source_id IN (' + ','.join('?' for _ in sources[offset:offset + 500]) + ')'
                   for offset in range(0, len(sources), 500)]
        query = '''SELECT record.source_id,record.record_key,record.revision,''' + digest + ''' AS sha256
            FROM discovery_records record JOIN ingestion_inspection_evidence inspection
            ON inspection.source_id=record.source_id AND inspection.record_key=record.record_key
            AND inspection.record_revision=record.revision AND inspection.state IN ('verified','incomplete')
            JOIN ingestion_channel_aliases alias ON alias.source_id=record.source_id
            JOIN ingestion_channels channel ON channel.id=alias.channel_id
            JOIN ingestion_routes route ON route.id='source:' || record.source_id AND route.mode='v2'
            WHERE (''' + ' OR '.join(clauses) + ') AND ' + publisher_role + "='institution' AND (" + quantities + ' IS NULL OR ' \
            + claim_policy + ' IS NULL OR CAST(' + claim_policy + ' AS TEXT)<>?) AND ' + digest + ''' IS NOT NULL
            AND (record.source_id>? OR record.source_id=? AND record.record_key>?)
            ORDER BY record.source_id,record.record_key LIMIT ?'''
        rows = db.execute(query, (*sources, str(CLAIM_POLICY), after[0], after[0], after[1], limit)).fetchall()
        if not rows and after != ['', '']:
            rows = db.execute(query, (*sources, str(CLAIM_POLICY), '', '', '', limit)).fetchall()
        following = [rows[-1]['source_id'], rows[-1]['record_key']] if rows else ['', '']
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='authorization_claims'",
                   (json.dumps(following), int(time.time())))
        return rows


def backfill_claims(repo, job):
    """Reparse one original archive, then atomically retain claims if its inputs remain current."""
    context = record_context(repo, job)
    expected = job['payload'].get('authorization_claim_backfill')
    if (not isinstance(expected, dict) or set(expected) != {'sha256', 'inspection', 'policy'} or expected['policy'] != CLAIM_POLICY
            or not isinstance(expected['sha256'], str) or len(expected['sha256']) != 64
            or not isinstance(expected['inspection'], str) or len(expected['inspection']) != 64):
        raise ValueError('Invalid claim backfill input')
    previous = _read_backfill_input(repo, job, context, expected)
    if isinstance(previous, Acknowledged):
        return previous
    return _run_backfill(repo, job, context, expected, previous)


def _read_backfill_input(repo, job, context, expected):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        row = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
            WHERE source_id=? AND record_key=? AND record_revision=?''',
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        if row is None:
            raise RouteChanged('Claim backfill inspection disappeared')
        previous = json.loads(row['payload'])
        if (('authorization_quantities' in previous and previous.get('authorization_claim_policy') == CLAIM_POLICY)
                or row['state'] not in ('verified', 'incomplete')
                or previous.get('sha256') != expected['sha256'] or identity(previous) != expected['inspection']
                or context['publisher']['kind'] != 'institution'):
            return _finish_without_change(db, job)
        if (previous.get('reader_revision') != context['reader_revision'] or previous.get('definition_hash') != identity(context['definition'])
                or previous.get('url') != context['record']['url'] or not current_inspection(previous)):
            raise RouteChanged('Claim backfill needs current scoped inspection evidence')
    return previous


def _run_backfill(repo, job, context, expected, previous):
    path, _ = read_public_archive(previous['archive_key'], previous['sha256'], LIMIT)
    from .ingestion_lead_inspection import _lead_scope
    section = _lead_scope(context, previous)
    section_json = json.dumps(section, ensure_ascii=False)
    if len(section_json.encode()) > 16384:
        raise ValueError('Claim backfill section exceeds its bounded input')
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
                       'revision': context['record_revision'], 'sha256': previous['sha256'],
                       'inspection': expected['inspection'], 'policy': CLAIM_POLICY}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'inspection', subject_payload, max_seconds=10)
    except Exception:
        wait_subject(repo, subject, subject_payload, 'claim_backfill_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt = None
    try:
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_claim_backfill_cpu',
            str(path), previous['url'], encode(previous['selector']), encode(previous['encoding_evidence']), section_json])
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            raise ValueError('Archived claim backfill CPU turn did not complete')
        result = json.loads(output['output'])
        if not isinstance(result, dict) or not isinstance(result.get('claims'), list) or len(result['claims']) > 32:
            raise ValueError('Invalid archived authorization claim output')
        from .ingestion_authorization_quantity import authorization_quantity
        if any(not isinstance(claim, dict) or not isinstance(claim.get('passage'), str)
               or not isinstance(claim.get('reference'), str)
               or authorization_quantity(claim['passage'], claim['reference']) != claim for claim in result['claims']):
            raise ValueError('Archived authorization claim failed passage validation')
        return _commit_claims(repo, job, context, previous, result['claims'])
    finally:
        if receipt is None:
            abandon_unlaunched_turn(repo, job, turn, 'waiting', 'claim_backfill_requires_revalidation')
        else:
            finish_turn(repo, turn, 'finished' if receipt['reason'] == 'finished' else 'waiting',
                        None if receipt['reason'] == 'finished' else 'claim_backfill_requires_revalidation')


def _commit_claims(repo, job, context, previous, claims):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
            WHERE source_id=? AND record_key=? AND record_revision=?''' + suffix,
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        if row is None or row['state'] not in ('verified', 'incomplete') or json.loads(row['payload']) != previous:
            raise RouteChanged('Claim backfill inspection changed before commit')
        payload = {**previous, 'authorization_quantities': claims, 'authorization_claim_policy': CLAIM_POLICY}
        retain_authorization_claims(db, context, payload)
        db.execute('''UPDATE ingestion_inspection_evidence SET payload=?,updated_at=?
            WHERE source_id=? AND record_key=? AND record_revision=?''',
            (encode(payload), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
        verify_lease(db, job)
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (int(time.time()), job['id']))
    return Acknowledged('claims_backfilled')


def _finish_without_change(db, job):
    verify_lease(db, job)
    db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
               (int(time.time()), job['id']))
    return Acknowledged('claim_backfill_not_needed')
