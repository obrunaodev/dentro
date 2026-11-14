"""Preview legacy identity recovery and queue ordinary evidence-backed admission."""
import json
import re

from .ingestion_admission import admission_decision
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import identity, transaction
from .job_queue import JobQueue
from .notice_details import canonical_notice_id, notice_identifier


def preview_identity_repairs(repo, after='', limit=50):
    """Read a bounded workspace page without changing records, routes or jobs."""
    if not isinstance(after, str) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid identity repair preview bounds')
    with repo.connection() as db:
        rows = db.execute('SELECT id,payload FROM contest_workspaces WHERE canonical_id IS NULL AND id>? ORDER BY id LIMIT ?',
                          (after, limit)).fetchall()
    candidates, unresolved = [], []
    for row in rows:
        workspace = json.loads(row['payload'])
        if workspace.get('ingestion_version') != 2 or workspace.get('kind') != 'edition' or workspace.get('notice_id') is not None:
            continue
        evidence = workspace['identity_evidence']
        try:
            context = evidence_context(repo, evidence['source_id'], evidence['record_key'], evidence['record_revision'], read_only=True)
            candidate = _candidate(row['id'], workspace, context)
        except RouteChanged:
            unresolved.append({'workspace_id': row['id'], 'reason': 'evidence_requires_revalidation'})
            continue
        if candidate is not None:
            candidates.append(candidate)
    return {'mode': 'preview', 'writes': 0, 'candidates': candidates, 'unresolved': unresolved,
            'cursor': rows[-1]['id'] if rows else after, 'complete': len(rows) < limit}


def _candidate(workspace_id, workspace, context):
    if workspace.get('ingestion_version') != 2 or workspace.get('kind') != 'edition' or workspace.get('notice_id') is not None:
        return None
    decision = admission_decision(context)
    if decision['action'] != 'admit' or decision['kind'] != 'edition' or decision['notice_id'] is None:
        return None
    text = context['record']['title'] + '\n' + (context['record'].get('excerpt') or '')
    if context['inspection'] is not None:
        text += '\n' + context['inspection']['text']
    notices = {canonical_notice_id(notice_identifier({'pages': [{'text': part}]}))
               for part in re.split(r'(?i)(?=\bedital\b)', text)} - {None}
    if len(notices) > 1 or notices and decision['notice_id'] not in notices:
        return None
    # Hash the replayed record and inspection, not just the text used by the parser.
    evidence_hash = identity({'record': context['record'], 'inspection': context['inspection'],
                              'reader_revision': context['reader_revision'], 'publisher': context['publisher'],
                              'definition': context['definition']})
    return {'workspace_id': workspace_id, 'old_notice_id': workspace['notice_id'],
            'new_notice_id': decision['notice_id'], 'source_id': context['source_id'],
            'record_key': context['record_key'], 'record_revision': context['record_revision'],
            'evidence_hash': evidence_hash, 'workspace_hash': identity(workspace)}


def queue_identity_repair(repo, candidate):
    """Revalidate one preview item and request the ordinary alias-aware admission worker."""
    required = {'workspace_id', 'old_notice_id', 'new_notice_id', 'source_id', 'record_key',
                'record_revision', 'evidence_hash', 'workspace_hash'}
    if not isinstance(candidate, dict) or set(candidate) != required:
        raise ValueError('Invalid identity repair candidate')
    context = evidence_context(repo, candidate['source_id'], candidate['record_key'], candidate['record_revision'])
    with transaction(repo) as db:
        require_record_context(db, context)
        row = db.execute('SELECT payload FROM contest_workspaces WHERE id=? AND canonical_id IS NULL',
                         (candidate['workspace_id'],)).fetchone()
        if row is None:
            raise RouteChanged('Identity repair workspace changed')
        workspace = json.loads(row['payload'])
        if _candidate(candidate['workspace_id'], workspace, context) != candidate:
            raise RouteChanged('Identity repair preview changed')
        fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
        key = 'identity-repair:' + identity(candidate)
        previous = db.execute('SELECT id FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if previous is not None:
            return previous['id']
        return JobQueue(repo).enqueue('ingestion_admission', key,
            {'source_id': context['source_id'], 'record_key': context['record_key'],
             'record_revision': context['record_revision'], '_ingestion_fence': fence}, transaction=db)


def main():
    """Print a bounded read-only identity repair manifest without initializing a database."""
    import argparse
    import os
    from .ingestion_migrate import ReadOnlyRepository
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite-path', help='Explicit legacy SQLite input; otherwise use DATABASE_URL')
    parser.add_argument('--after', default='')
    parser.add_argument('--limit', type=int, default=50)
    args = parser.parse_args()
    repo = ReadOnlyRepository(os.environ.get('DATABASE_URL', ''), args.sqlite_path)
    print(json.dumps(preview_identity_repairs(repo, args.after, args.limit), ensure_ascii=False))


if __name__ == '__main__':
    main()
