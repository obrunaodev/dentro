"""Requalify idle container inventories when their decision policy changes."""
import json
import time

from .ingestion_container import request_container_inventory
from .ingestion_container_reuse import container_signature
from collectors.archive import ArchiveEvidenceUnavailable
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import IngestionContention, canonical_workspace, identifier, try_lock_admission_pool, locked_row, transaction


def dispatch_container_refreshes(repo, sources, limit=100):
    """Rotate through bounded current records without reviving an unchanged exhausted scan."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid container refresh scope')
    sources = sorted({identifier(source) for source in sources})
    jobs = []
    for candidate in _candidate_batch(repo, sources, limit):
        try:
            context = evidence_context(repo, candidate['source_id'], candidate['record_key'], candidate['record_revision'])
            job = _requalify(repo, candidate, context)
        except ArchiveEvidenceUnavailable:
            with transaction(repo) as db:
                db.execute('''INSERT INTO ingestion_container_refresh_gaps VALUES (?,?,?,?,?,?) ON CONFLICT(source_id,record_key,record_revision)
                    DO UPDATE SET scan_id=excluded.scan_id,reason=excluded.reason,updated_at=excluded.updated_at''',
                    (candidate['id'], candidate['source_id'], candidate['record_key'], candidate['record_revision'],
                     'archive_missing_or_corrupt', int(time.time())))
            continue
        except (RouteChanged, IngestionContention):
            continue
        with transaction(repo) as db:
            db.execute('DELETE FROM ingestion_container_refresh_gaps WHERE source_id=? AND record_key=? AND record_revision=?',
                       (candidate['source_id'], candidate['record_key'], candidate['record_revision']))
        if job is not None:
            jobs.append(job)
    return jobs


def _candidate_batch(repo, sources, limit):
    if not sources:
        return []
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('containers','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='containers'" + suffix).fetchone()[0]
        clauses = ['scan.source_id IN (' + ','.join('?' for _ in sources[offset:offset + 500]) + ')'
                   for offset in range(0, len(sources), 500)]
        sql = """SELECT scan.* FROM ingestion_container_scans scan JOIN discovery_records record
            ON record.source_id=scan.source_id AND record.record_key=scan.record_key
            AND record.revision=scan.record_revision WHERE scan.id>? AND scan.state IN ('ready','complete')
            AND (""" + ' OR '.join(clauses) + ') ORDER BY scan.id LIMIT ?'
        rows = db.execute(sql, (cursor, *sources, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(sql, ('', *sources, limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='containers'",
                   (rows[-1]['id'] if rows else '', int(time.time())))
    return rows


def _requalify(repo, candidate, context):
    if context.get('inspection') is None or 'links' not in context['inspection']:
        return None
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
        require_record_context(db, context)
        try_lock_admission_pool(db)
        workspace_id = canonical_workspace(db, candidate['workspace_id'])
        if workspace_id != candidate['workspace_id']:
            return None
        workspace = json.loads(locked_row(db, 'contest_workspaces', 'id', workspace_id)['payload'])
        from .ingestion_encoding_context import current_inspection, request_inspection_requalification
        if not current_inspection(context['inspection']):
            job = request_inspection_requalification(db, repo, context, fence)
            if job is not None:
                _dirty_projection(db, workspace_id)
            return job
        from .ingestion_relationship_recovery import needs_relationship_recovery, request_relationship_recovery
        if needs_relationship_recovery(context['inspection']):
            return request_relationship_recovery(db, repo, context, fence)
        signature = container_signature(context, workspace)
        query = '''SELECT scan.id FROM ingestion_container_scans scan JOIN ingestion_container_contexts marker
            ON marker.scan_id=scan.id WHERE scan.source_id=? AND scan.record_key=? AND scan.record_revision=?
            AND scan.workspace_id=? AND scan.digest=? AND marker.fingerprint=? LIMIT 1'''
        args = (context['source_id'], context['record_key'], context['record_revision'], workspace_id,
                context['inspection']['sha256'], signature)
        existing = db.execute(query, args).fetchone()
        if existing is not None:
            from .ingestion_linked_act_preview import wake_changed_linked_acts, wake_uninspected_linked_acts
            wake_changed_linked_acts(db, repo, context, workspace, existing['id'], fence)
            wake_uninspected_linked_acts(db, repo, context, workspace, existing['id'], fence)
            return None
        request_container_inventory(db, repo, context, workspace, fence)
        created = db.execute(query, args).fetchone()
        if created is None:
            return None
        _dirty_projection(db, workspace_id)
        job = db.execute('SELECT id FROM worker_jobs WHERE job_key=?', ('container_inventory:' + created['id'],)).fetchone()
        return job['id'] if job is not None else None


def _dirty_projection(db, workspace_id):
    db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
        (workspace_id,))
