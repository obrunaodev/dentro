"""Finish archived official PDFs through durable CPU jobs, independently of chat."""
import json
import hashlib
import re
import time
from datetime import datetime
from pathlib import Path
import os

from pypdf import PdfReader

from .job_queue import JobQueue, verify_lease
from .official_context import official_documents
from .pdf_refresh import EXTRACTION_VERSION, refresh_pdf_text
from .pdf_ocr import page_needs_ocr
from .assessment import ASSESSMENT_VERSION
from .assessment import normalized
from .catalog_window import contest_age, catalog_window
from .evidence_text import opening_document
from .observation_inputs import observation_input, recheck_input


def register_documents(repo, observations, job_lease=None, observation_token=None):
    """Register authorized full PDFs without expanding isolated diary acts or page selections."""
    if not isinstance(observations, list) or any(not isinstance(observation, dict) for observation in observations):
        raise ValueError('Invalid extraction observations')
    candidates = [{**observation, 'documents': [document for document in observation.get('documents', [])
                   if document.get('archive_key') and document.get('media_type') == 'application/pdf'
                   and not _outside_catalog(observation, document)]}
                  for observation in observations if observation.get('documents')]
    documents = official_documents([observation for observation in candidates if observation['documents']])
    origins = {observation['url']: observation for observation in candidates}
    with repo.connection() as db:
        if job_lease is not None:
            verify_lease(db, job_lease)
        if observation_token is not None:
            recheck_input(db, observation_token)
        for document in documents:
            key = document.get('archive_key')
            if (not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key)
                    or document.get('act_isolated') or document.get('act_sha256')
                    or document.get('kind') in ('gazette_act', 'gazette_page')
                    or document.get('media_type', '').split(';')[0] != 'application/pdf'):
                continue
            # Only identity and provenance enter the queue registry, never entire PDF text.
            stored = {name: document[name] for name in ('id', 'url', 'title', 'archive_key', 'kind', 'media_type') if name in document}
            origin = origins[document['observation_url']]
            db.execute('''INSERT INTO document_origins(digest,archive_key,url,publication_url)
                VALUES (?,?,?,?) ON CONFLICT DO NOTHING''',
                (key.split('/')[1], key, document['url'], document['observation_url']))
            stored['historical_research'] = origin.get('source_definition', {}).get('role') == 'history'
            if document.get('published_at'):
                stored['published_at'] = document['published_at']
            db.execute('''INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at)
                VALUES (?,?,?,'pending',?) ON CONFLICT(archive_key) DO UPDATE SET document=excluded.document,
                status='pending',updated_at=excluded.updated_at
                WHERE extraction_documents.status='scope_excluded' ''',
                (key, 'extraction:' + hashlib.sha256(key.encode()).hexdigest(),
                 json.dumps(stored, ensure_ascii=False), int(time.time())))


def _outside_catalog(observation, document):
    if observation.get('source_definition', {}).get('role') == 'history':
        return False
    window = catalog_window()
    date = document.get('published_at') or observation.get('published_at')
    title_date = re.match(r'^\s*(\d{2}/\d{2}/\d{4})\b', document.get('title', document.get('label', '')))
    if title_date:
        date = title_date[1]
    if isinstance(date, str):
        for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                published = datetime.strptime(date[:10], pattern).date().isoformat()
            except ValueError:
                continue
            if published < window['from_date'] or published > window['as_of']:
                return True
            break
    if document.get('kind') == 'amendment' or not opening_document(document, normalized):
        return False
    # A recent download of an old opening notice must not restart its catalog window.
    age = contest_age({'source_url': document['url']}, [{**observation, 'documents': [document]}])
    return age['reason'] in ('before_window', 'future_publication')


def scan_archives(repo, job):
    """Backfill existing observations with a persistent keyset cursor, including after restarts."""
    with repo.connection() as db:
        verify_lease(db, job)
        cursor = db.execute('SELECT observation_id FROM extraction_scan WHERE id=1').fetchone()['observation_id']
        rows = db.execute('''SELECT source_observations.rowid AS id FROM source_observations
            WHERE source_observations.rowid>? ORDER BY source_observations.rowid LIMIT 100''', (cursor,)).fetchall()
    for row in rows:
        with repo.connection() as db:
            current = observation_input(db, row['id'])
        register_documents(repo, [json.loads(current['payload'])], job, current['storage_token'])
    if rows:
        with repo.connection() as db:
            verify_lease(db, job)
            db.execute('UPDATE extraction_scan SET observation_id=? WHERE id=1', (rows[-1]['id'],))
    return {'observations_scanned': len(rows)}


def dispatch_extraction(repo, queue, now):
    """Schedule unfinished extraction without resetting exhausted jobs or repeating complete PDFs."""
    if type(now) is not int or now < 0:
        raise ValueError('Invalid extraction dispatch time')
    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
        from .workspace_processing import dispatch_workspaces
        dispatch_workspaces(repo, queue, now)
        return
    if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1':
        upgrade_extraction_policy(repo)
    with repo.connection() as db:
        db.execute("""UPDATE worker_jobs SET priority=20 WHERE kind='extraction' AND state='queued' AND priority<20
            AND job_key IN (SELECT job_key FROM extraction_documents WHERE processed_pages>0
                           AND status NOT IN ('extracted','scope_excluded','quarantined','waiting_vision','waiting_ocr','waiting_layout'))""")
        pending = db.execute('''SELECT 1 FROM source_observations WHERE source_observations.rowid>
            (SELECT observation_id FROM extraction_scan WHERE id=1) LIMIT 1''').fetchone()
        rows = db.execute("""SELECT extraction_documents.archive_key,extraction_documents.job_key,extraction_documents.processed_pages,extraction_documents.document FROM extraction_documents
            LEFT JOIN worker_jobs ON worker_jobs.job_key=extraction_documents.job_key
            WHERE extraction_documents.status NOT IN ('extracted','scope_excluded','quarantined','waiting_vision','waiting_ocr','waiting_layout') AND
            (worker_jobs.state IS NULL OR worker_jobs.state IN ('succeeded','cancelled'))
            ORDER BY extraction_documents.updated_at,extraction_documents.archive_key LIMIT 200""").fetchall()
    if pending:
        queue.enqueue('extraction_scan', 'extraction_scan', {}, priority=15)
    for row in rows:
        key = row['job_key']
        previous = queue.get(key)
        if previous is None or now - previous['updated_at'] >= 30:
            # Finish already-started documents before spreading one batch across the entire incoming backlog.
            document = json.loads(row['document'])
            catalog = (os.environ.get('DENTRO_PRIORITIZE_CATALOG') == '1' and not document.get('historical_research')
                       and document.get('kind') in ('edital', 'opening', 'authorization', 'amendment', 'later_act'))
            queue.enqueue('catalog_extraction' if catalog else 'extraction', key,
                          {'archive_key': row['archive_key']}, priority=40 if catalog else 20 if row['processed_pages'] else 10)


def upgrade_extraction_policy(repo):
    """Revalidate legacy documents once per policy without resetting old failed job identities."""
    from .document_quality import POLICY_VERSION
    prefix = f'extraction:v{POLICY_VERSION}:'
    with repo.connection() as db:
        rows = db.execute('''SELECT archive_key,job_key FROM extraction_documents
            WHERE job_key NOT LIKE ? AND status<>'scope_excluded' ORDER BY updated_at LIMIT 200''', (prefix + '%',)).fetchall()
        for row in rows:
            key = prefix + hashlib.sha256(row['archive_key'].encode()).hexdigest()
            db.execute("""UPDATE worker_jobs SET state='cancelled',last_error='Superseded extraction policy'
                WHERE job_key=? AND state='queued'""", (row['job_key'],))
            db.execute("UPDATE extraction_documents SET job_key=?,status='pending' WHERE archive_key=?",
                       (key, row['archive_key']))


def extract_archive(repo, job):
    """Persist per-page progress; no-progress failures use the queue's bounded retry policy."""
    _validate_archive_job(job)
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('SELECT * FROM extraction_documents WHERE archive_key=?',
                         (job['payload']['archive_key'],)).fetchone()
    if row is None:
        return None
    if job['kind'] == 'contest_extraction':
        with repo.connection() as db:
            workspace = db.execute('''SELECT w.processing_state FROM contest_workspaces w JOIN workspace_documents d
                ON d.workspace_id=w.id WHERE w.id=? AND d.archive_key=?''',
                (job['payload'].get('workspace_id'), job['payload']['archive_key'])).fetchone()
        if workspace is None or workspace['processing_state'] == 'excluded':
            return None
    if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1' and job['kind'] not in ('document_resume', 'contest_resume') and job['job_key'] != row['job_key']:
        return None
    document = json.loads(row['document'])
    context = {'url': document['url'], 'title': document['title']}
    if document.get('historical_research'):
        context['source_definition'] = {'role': 'history'}
    if _outside_catalog(context, document):
        with repo.connection() as db:
            verify_lease(db, job)
            db.execute("UPDATE extraction_documents SET status='scope_excluded',updated_at=? WHERE archive_key=?",
                       (int(time.time()), row['archive_key']))
        return None
    progressive = os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1'
    if progressive:
        from .document_pipeline import advance_document
        document = advance_document(repo, job, document)
    else:
        document = refresh_pdf_text(document, extract=True, repo=repo)
    if progressive and os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') == '1':
        from .document_facts import request_document_facts
        request_document_facts(repo, job, row['archive_key'], document)
    if 'extraction_version' not in document:
        raise ValueError('Archived PDF is unavailable for extraction')
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive')))
    total = len(PdfReader(str(root / row['archive_key'])).pages)
    readable = {page['page'] for page in document['pages'] if page.get('validation', {}).get('accepted')
                or not page_needs_ocr(page['text'])
                or page.get('extraction_method') == 'ocr'
                or page.get('extraction_method') == 'docling' and page['text'].strip()}
    unresolved = sorted(set(range(1, total + 1)) - readable)
    status = (document['status'] if progressive else
              document['status'] if not unresolved else 'extracted_partial' if readable else 'needs_ocr')
    if progressive and document.get('waiting_for_layout'):
        status = 'waiting_layout'
    elif progressive and document.get('waiting_for_ocr'):
        status = 'waiting_ocr'
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute('''UPDATE extraction_documents SET status=CASE WHEN ?='waiting_layout' THEN status ELSE ? END,
            readable_pages=?,total_pages=?,processed_pages=?,
            unresolved_pages=?,updated_at=? WHERE archive_key=?''',
            (status, status, len(readable), total, len(document['pages']), json.dumps(unresolved), int(time.time()), row['archive_key']))
        if status == 'extracted' and progressive:
            from .document_quality import POLICY_VERSION
            queue = JobQueue(repo)
            fingerprint = hashlib.sha256(row['archive_key'].encode()).hexdigest()
            if os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') != '1':
                queue.enqueue('document_classification', f'documentclassify:{ASSESSMENT_VERSION}:{POLICY_VERSION}:{fingerprint}',
                              {'archive_key': row['archive_key']}, priority=30, transaction=db)
            if os.environ.get('DENTRO_SEMANTIC_URL'):
                queue.enqueue('semantic_index', 'semantic:' + fingerprint,
                              {'archive_key': row['archive_key']}, priority=20, transaction=db)
    if status == 'extracted' and not progressive:
        result=reassess_archive(repo, row['archive_key'], job)
        from .job_queue import Acknowledged
        if isinstance(result,Acknowledged):return result
        if os.environ.get('DENTRO_SEMANTIC_URL'):
            JobQueue(repo).enqueue('semantic_index', 'semantic:' + hashlib.sha256(row['archive_key'].encode()).hexdigest(),
                                  {'archive_key': row['archive_key']}, priority=20)
    return {'status': 'failed' if not progressive and status != 'extracted' and len(document['pages']) <= row['processed_pages']
            and len(readable) <= row['readable_pages'] else status,
            'readable_pages': len(readable), 'total_pages': total, 'unresolved_pages': unresolved,
            'extraction_version': EXTRACTION_VERSION}


def classify_archive(repo, job):
    """Publish document facts separately from extraction after checking canonical validation."""
    _validate_archive_job(job)
    if os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') == '1':
        from .document_facts import publish_document_facts
        return publish_document_facts(repo, job)
    from .document_quality import POLICY_VERSION
    with repo.connection() as db:
        verify_lease(db, job)
        state = db.execute('SELECT state,policy_version FROM document_processing WHERE digest=?',
                           (job['payload']['archive_key'].split('/')[1],)).fetchone()
    if state is None or state['state'] != 'validated' or state['policy_version'] != POLICY_VERSION:
        return None
    result=reassess_archive(repo, job['payload']['archive_key'], job)
    from .job_queue import Acknowledged
    if isinstance(result,Acknowledged):return result
    return {'classified_archive': job['payload']['archive_key']}


def reassess_archive(repo, archive_key, job, evidence_revision=None):
    """Reclassify the latest original publication evidence after previously unread pages recover."""
    _validate_archive_job(job)
    from .document_quality import POLICY_VERSION
    if not isinstance(archive_key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', archive_key):
        raise ValueError('Invalid reassessment archive key')
    if archive_key!=job['payload']['archive_key']:
        raise ValueError('Reassessment archive does not match its leased job')
    with repo.connection() as db:verify_lease(db,job)
    from .document_reassessment_refs import reference_page
    from .document_reassessment_turn import history_ready, continue_reassessment, current_reference
    ready=history_ready(repo,job)
    progress=job['payload'].get('reassessment',{})
    cursor=progress.get('cursor') if progress.get('revision')==evidence_revision else None
    if ready and not job['payload'].get('reference_history_complete',False):
        cursor=None
    job['payload']['reference_history_complete']=ready
    page=reference_page(repo,archive_key.split('/')[1],cursor)
    if cursor is None and page['cursor'] is not None:
        payload={**job['payload'],'reassessment':{'revision':evidence_revision,'cursor':{**page['cursor'], 'after_id':min(r['observation_id'] for r in page['references'])-1,'after_url':''}}}
        with repo.connection() as db:
            verify_lease(db,job)
            db.execute('UPDATE worker_jobs SET payload=? WHERE id=?',(json.dumps(payload),job['id']))
        job['payload']=payload
    for reference in page['references']:
        with repo.connection() as db:verify_lease(db,job)
        row=current_reference(repo,reference)
        if row is None:continue
        observation=json.loads(row['payload'])
        original=next((doc for doc in observation.get('documents',[]) if doc.get('sha256')==reference['digest']
                       and doc.get('url')==reference['document_url']),None)
        if original is None:continue
        authorized = {document['url'] for document in official_documents([observation])}
        if original['url'] not in authorized:
            continue
        observation['documents'] = [refresh_pdf_text(document, repo=repo) if document['url'] in authorized
                                   and document.get('url') == reference['document_url'] else document for document in observation.get('documents', [])]
        if evidence_revision is not None:
            from .notice_evidence import supporting_notice_documents
            target = next(document for document in observation['documents'] if document.get('url') == reference['document_url'])
            supporting = supporting_notice_documents(observation, target, normalized)
            # A listing URL can contain many concursos. Give the selected official
            # PDF its own identity while retaining the listing's provenance.
            observation = {**observation, 'listing_url': observation['url'], 'url': target['url'],
                           'classification_document_url': target['url'], 'documents': [target, *supporting]}
        repo.record_source_run(row['source_id'], {'source': row['source_id'], 'status': 'partial',
            'checked_at': row['checked_at'], 'collection_mode': 'reclassification',
            'reclassified_observation_id': row['id'], 'target_version': ASSESSMENT_VERSION,
            'extraction_policy_version': POLICY_VERSION if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1' else 0,
            'extraction_archive_key': archive_key,
            **({'extraction_evidence_revision': evidence_revision} if evidence_revision is not None else {}),
            'observations': [observation]}, job_lease=job, observation_token=row['storage_token'])

    if not page['exhausted']:
        return continue_reassessment(repo,job,evidence_revision,page['cursor'],'reference_page_continuation')
    if not ready:
        generation=job['payload'].get('reference_backfill_generation',0)
        return continue_reassessment(repo,job,evidence_revision,None,'reference_history_pending_or_unresolved',min(3600,30*2**min(generation,7)))
    return {'exhausted':True}


def index_archive(repo, job):
    """Index recovered official text separately so search failures cannot invalidate completed OCR."""
    _validate_archive_job(job)
    from .passage_search import document_passages
    from .semantic_search import index_passages
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('SELECT document FROM extraction_documents WHERE archive_key=?',
                         (job['payload']['archive_key'],)).fetchone()
    if row is None:
        return None
    document = refresh_pdf_text(json.loads(row['document']), repo=repo)
    passages = list(document_passages([document]))
    if not passages:
        raise ValueError('No recovered passages available for semantic indexing')
    index_passages(passages)
    return {'indexed_passages': len(passages)}


def _validate_archive_job(job):
    if (not isinstance(job, dict) or not isinstance(job.get('payload'), dict)
            or not isinstance(job['payload'].get('archive_key'), str)
            or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', job['payload']['archive_key'])):
        raise ValueError('Invalid archive extraction job')


def extraction_summary(repo):
    """Expose aggregate extraction progress without document text or private file paths."""
    with repo.connection() as db:
        rows = db.execute('''SELECT status,COUNT(*) AS documents,SUM(readable_pages) AS readable_pages,
            SUM(total_pages) AS total_pages FROM extraction_documents WHERE status<>'scope_excluded' GROUP BY status''').fetchall()
        dead = db.execute("SELECT COUNT(*) AS count FROM worker_jobs WHERE kind IN ('extraction','catalog_extraction') AND state='dead'").fetchone()['count']
        indexing = db.execute("SELECT state,COUNT(*) AS documents FROM worker_jobs WHERE kind='semantic_index' GROUP BY state").fetchall()
        pipeline = db.execute('SELECT state,COUNT(*) AS documents FROM document_processing GROUP BY state').fetchall()
    from .storage_pressure import collection_pressure
    return {'statuses': [dict(row) for row in rows], 'failed_jobs': dead,
            'semantic_indexing': [dict(row) for row in indexing],
            'pipeline': [dict(row) for row in pipeline], 'download_pressure': collection_pressure(repo)}
