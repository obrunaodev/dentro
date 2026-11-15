"""Fence finite classification continuations with the existing job lease."""
import json
import time
from .job_queue import Acknowledged, verify_lease
from .document_reference_backfill import BackfillInputChanged, backfill_references
from .observation_inputs import observation_input


def history_ready(repo, job):
    """Advance at most one metadata backfill turn; unresolved history never means no evidence."""
    try:
        generation=job['payload'].get('reference_backfill_generation',0)
        if type(generation) is not int or generation<0:
            raise ValueError('Invalid historical reference retry generation')
        state=backfill_references(repo,'reassessment-v1-'+str(generation))
        if state['complete'] and not state['all_migrated']:
            # A finished run is immutable accounting; a fresh bounded pass can observe repaired metadata.
            job['payload']['reference_backfill_generation']=generation+1
        return state['all_migrated']
    except BackfillInputChanged:
        return False


def continue_reassessment(repo,job,revision,cursor,reason,delay=1):
    """Atomically save traversal state and yield without spending a failure attempt."""
    payload={**job['payload'],'reassessment':{'revision':revision,'cursor':cursor}}
    with repo.connection() as db:
        verify_lease(db,job)
        db.execute('''UPDATE worker_jobs SET payload=?,state='queued',available_at=?,updated_at=?,
            attempts=attempts-1,lease_token=NULL,lease_until=NULL,last_error=? WHERE id=?''',
            (json.dumps(payload),int(time.time())+delay,int(time.time()),reason,job['id']))
    return Acknowledged('deferred')


def current_reference(repo,reference):
    """Resolve one exact original observation and reject superseded publisher evidence."""
    with repo.connection() as db:
        # SQL JSON expressions are adapter-specific; never search observation payload text.
        mode="(r.result::jsonb->>'collection_mode')" if hasattr(db,'raw') else "json_extract(r.result,'$.collection_mode')"
        root="(o.payload::jsonb->>'url')" if hasattr(db,'raw') else "json_extract(o.payload,'$.url')"
        row=db.execute('''SELECT o.rowid AS id,'''+root+''' AS publication_url
            FROM source_observations o JOIN source_runs r ON r.id=o.run_id
            WHERE o.rowid=? AND r.source_id=? AND r.source_id<>'history'
            AND COALESCE('''+mode+''','daily')<>'reclassification' ''',
            (reference['observation_id'],reference['source_id'])).fetchone()
        if row is None:return None
        publication=row['publication_url']
        url="(o.payload::jsonb->>'url')" if hasattr(db,'raw') else "json_extract(o.payload,'$.url')"
        checked="CAST(r.checked_at AS TIMESTAMPTZ)" if hasattr(db,'raw') else 'julianday(r.checked_at)'
        current=db.execute('SELECT sha256 FROM source_document_versions WHERE source_id=? AND url=?',
            (reference['source_id'],reference['document_url'])).fetchone()
        if current is not None and current['sha256']!=reference['digest']:return None
        latest=db.execute('''SELECT o.rowid AS id FROM source_document_references ref
            JOIN source_observations o ON o.rowid=ref.observation_id JOIN source_runs r ON r.id=o.run_id
            WHERE ref.source_id=? AND ref.document_url=? AND '''+url+'''=?
            AND COALESCE('''+mode+''','daily')<>'reclassification'
            ORDER BY '''+checked+''' DESC,o.rowid DESC LIMIT 1''',
            (reference['source_id'],reference['document_url'],publication)).fetchone()
        return observation_input(db, row['id'], reference['source_id']) if latest is not None and latest['id']==row['id'] else None
