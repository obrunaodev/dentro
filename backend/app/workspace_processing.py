"""Schedule bounded CPU inspection before deeper processing within each concurso workspace."""
import hashlib
import json


def reconcile_workspaces(repo, now):
    """Stop deeper CPU admission for concursos already proven closed, finalized or cancelled."""
    from .workspace_views import known_concurso
    from .catalog_eligibility import catalog_eligibility
    if type(now) is not int or now < 0:
        raise ValueError('Invalid reconciliation time')
    catalog = repo.catalog()
    with repo.connection() as db:
        rows = db.execute('''SELECT id,payload,processing_state FROM contest_workspaces
            WHERE canonical_id IS NULL AND (reconciled_at<? OR updated_at>reconciled_at)
            ORDER BY reconciled_at,id LIMIT 200''', (now - 60,)).fetchall()
    for row in rows:
        item = json.loads(row['payload'])
        with repo.connection() as db:
            documents = [dict(doc) for doc in db.execute('SELECT url FROM workspace_documents WHERE workspace_id=?', (row['id'],))]
        known = known_concurso(item, documents, catalog)
        decision = catalog_eligibility(known) if known is not None else None
        excluded = decision is not None and (decision['stage'] in ('registration_closed', 'finalized') or decision['cancelled'])
        with repo.connection() as db:
            if excluded:
                item['eligibility'] = {'status': 'excluded', 'reason': decision['reason']}
                db.execute("UPDATE contest_workspaces SET processing_state='excluded',payload=?,reconciled_at=? WHERE id=?",
                           (json.dumps(item, ensure_ascii=False), now, row['id']))
            elif decision is not None and decision['eligible'] and row['processing_state'] == 'excluded':
                item['eligibility'] = {'status': 'eligible', 'reason': decision['reason']}
                db.execute("""UPDATE contest_workspaces SET processing_state='queued',payload=?,reconciled_at=?
                    WHERE id=? AND canonical_id IS NULL AND processing_state='excluded'""",
                           (json.dumps(item, ensure_ascii=False), now, row['id']))
            else:
                db.execute('UPDATE contest_workspaces SET reconciled_at=? WHERE id=?', (now, row['id']))


def dispatch_workspaces(repo, queue, now):
    """Inspect known PDF headers first, then admit essential files from at most two concursos."""
    if type(now) is not int or now < 0:
        raise ValueError('Invalid workspace dispatch time')
    reconcile_workspaces(repo, now)
    promote_workspace_downloads(repo)
    with repo.connection() as db:
        triage = db.execute('''SELECT DISTINCT d.archive_key FROM workspace_documents d
            JOIN extraction_documents e ON e.archive_key=d.archive_key
            LEFT JOIN workspace_triage t ON t.archive_key=d.archive_key
            WHERE d.priority>0 AND t.archive_key IS NULL ORDER BY d.archive_key LIMIT 100''').fetchall()
    for row in triage:
        key = 'documenttriage:' + hashlib.sha256(row['archive_key'].encode()).hexdigest()
        previous = queue.get(key)
        if previous is None or previous['state'] == 'cancelled':
            queue.enqueue('document_triage', key, {'archive_key': row['archive_key']}, priority=80)
    active = admit_sessions(repo, now)
    for workspace in active:
        schedule_session_file(repo, queue, workspace, now)


def promote_workspace_downloads(repo):
    """Move retained essential downloads into the foreground when a concurso is identified later."""
    with repo.connection() as db:
        url = repo._json_field(db, 'worker_jobs.payload', 'url')
        db.execute(f'''UPDATE worker_jobs SET kind='contest_download' WHERE kind='document_links' AND state='queued'
            AND (EXISTS (SELECT 1 FROM workspace_documents d JOIN contest_workspaces w ON w.id=d.workspace_id
                WHERE d.url={url} AND d.priority>0 AND w.processing_state NOT IN ('excluded','redirected'))
            OR EXISTS (SELECT 1 FROM workspace_publications p JOIN contest_workspaces w ON w.id=p.workspace_id
                WHERE p.url={url} AND w.processing_state NOT IN ('excluded','redirected')))''')


def admit_sessions(repo, now):
    """Reserve at most two persistent concurso sessions until their CPU work finishes or needs recovery."""
    if type(now) is not int or now < 0:
        raise ValueError('Invalid processing admission time')
    with repo.connection() as db:
        db.execute('SELECT pg_advisory_xact_lock(74201932)' if hasattr(db, 'raw') else 'BEGIN IMMEDIATE')
        db.execute('''UPDATE contest_workspaces SET processing_state='finished' WHERE processing_state='active'
            AND NOT EXISTS (SELECT 1 FROM workspace_documents d JOIN extraction_documents e ON e.archive_key=d.archive_key
                WHERE d.workspace_id=contest_workspaces.id AND d.priority>0
                AND e.status NOT IN ('extracted','scope_excluded','quarantined','waiting_vision'))''')
        active = [row['id'] for row in db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active' ORDER BY processing_started_at,id")]
        slots = max(0, 2 - len(active))
        pending = db.execute('''SELECT w.id FROM contest_workspaces w WHERE w.processing_state NOT IN ('active','excluded','redirected')
            AND EXISTS (SELECT 1 FROM workspace_documents d JOIN extraction_documents e ON e.archive_key=d.archive_key
                JOIN workspace_triage t ON t.archive_key=e.archive_key WHERE d.workspace_id=w.id AND d.priority>0
                AND e.status NOT IN ('extracted','scope_excluded','quarantined','waiting_vision'))
            ORDER BY w.processing_started_at,w.updated_at,w.id LIMIT ?''', (slots,)).fetchall()
        for row in pending:
            db.execute("UPDATE contest_workspaces SET processing_state='active',processing_started_at=? WHERE id=?", (now, row['id']))
            active.append(row['id'])
    return active


def schedule_session_file(repo, queue, workspace, now):
    """Advance one essential file per active concurso without admitting another while layout or OCR is pending."""
    if not isinstance(workspace, str) or type(now) is not int or now < 0:
        raise ValueError('Invalid processing session')
    with repo.connection() as db:
        row = db.execute('''SELECT d.priority,e.archive_key,e.job_key,e.status FROM workspace_documents d
            JOIN extraction_documents e ON e.archive_key=d.archive_key JOIN workspace_triage t ON t.archive_key=e.archive_key
            WHERE d.workspace_id=? AND d.priority>0 AND e.status NOT IN ('extracted','scope_excluded','quarantined','waiting_vision')
            ORDER BY CASE WHEN e.processed_pages>0 OR e.status IN ('waiting_layout','waiting_ocr') THEN 0 ELSE 1 END,
            d.priority DESC,e.archive_key LIMIT 1''', (workspace,)).fetchone()
        if row is None or row['status'] in ('waiting_layout', 'waiting_ocr'):
            return
        resume = repo._json_field(db, 'worker_jobs.payload', 'archive_key')
        if db.execute(f"SELECT 1 FROM worker_jobs WHERE kind='contest_resume' AND state IN ('queued','running') AND {resume}=? LIMIT 1", (row['archive_key'],)).fetchone():
            return
        payload = {'archive_key': row['archive_key'], 'workspace_id': workspace}
        db.execute("UPDATE worker_jobs SET kind='contest_extraction',payload=? WHERE job_key=? AND state='queued'", (json.dumps(payload), row['job_key']))
    previous = queue.get(row['job_key'])
    if previous is None or previous['state'] in ('succeeded', 'cancelled') and now - previous['updated_at'] >= 15:
        queue.enqueue('contest_extraction', row['job_key'], payload, priority=row['priority'])


def processing_status(documents):
    """Describe document coverage independently of concurso lifecycle and eligibility."""
    if not isinstance(documents, list):
        raise ValueError('Invalid workspace processing inventory')
    essential = [doc for doc in documents if (doc['priority'] <= 2 if doc.get('ingestion_version') == 2 else doc['priority'] >= 60)]
    if not essential or any(not doc.get('archive_key') for doc in essential):
        return 'initial_inspection'
    if any(doc.get('triage_status') is None for doc in essential):
        return 'initial_inspection'
    if any(doc.get('extraction_status') in ('quarantined', 'waiting_vision') or doc.get('triage_status') == 'recovery_needed' for doc in essential):
        return 'recovery_needed'
    if all(doc.get('extraction_status') == 'extracted' for doc in essential):
        if any((doc['priority'] >= 3 if doc.get('ingestion_version') == 2 else doc['priority'] > 0)
               and doc.get('extraction_status') != 'extracted' for doc in documents):
            return 'processing_supplementary'
        return 'essential_documents_processed'
    return 'processing_documents'
