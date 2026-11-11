"""Consume immutable validation events with resumable, bounded dependency scans."""
import json
import time
import hashlib
import threading
from contextlib import contextmanager

from .ingestion_routes import RouteChanged
from .ingestion_storage import IngestionContention, canonical_workspace, try_lock_admission_pool, lock_workspace_plan, transaction, workspace_plan


_SQLITE_DELIVERY_LOCK=threading.RLock()


@contextmanager
def _delivery_lock(repo,event):
    with repo.connection() as db:
        if hasattr(db,'raw'):
            key=int.from_bytes(hashlib.sha256(('validation-delivery:'+event).encode()).digest()[:8],'big',signed=True)
            yield db.execute('SELECT pg_try_advisory_xact_lock(?)',(key,)).fetchone()[0]
        else:
            with _SQLITE_DELIVERY_LOCK:
                yield True


def affected_workspace_query(repo, db, correlated=False, policy_gap=False):
    """Find document and opening-preview owners without parsing files or traversing URLs."""
    if type(correlated) is not bool or type(policy_gap) is not bool:
        raise ValueError('Invalid validation dependency query')
    digest='required.document_sha256' if policy_gap else 'decision.document_sha256' if correlated else '?'
    page='ref.page' if policy_gap else 'decision.page' if correlated else '?'
    revision=repo._json_field(db,'association.desired_input','raw_revision')
    closing=repo._json_field(db,'association.desired_input','context','unit_locator','closing_evidence','locator','page')
    supporting=repo._json_field(db,'association.desired_input','context','unit_locator','closing_evidence','supporting_pages')
    if hasattr(db,'raw'):
        support_match='('+supporting+')::jsonb -> CAST(changed.page AS TEXT) IS NOT NULL'
    else:
        support_match="json_type("+supporting+", '$.\"' || CAST(changed.page AS TEXT) || '\"') IS NOT NULL"
    if policy_gap:
        changed='''EXISTS (SELECT 1 FROM ingestion_unit_page_refs ref
            WHERE ref.association_id=association.id AND ref.generation=association.desired_generation)
            OR '''+closing+' IS NOT NULL'
    else:
        # Bind once so correlated publication reads and event deliveries share the same predicate.
        changed='''EXISTS (SELECT 1 FROM (SELECT '''+page+''' AS page) changed WHERE
            EXISTS (SELECT 1 FROM ingestion_unit_page_refs ref WHERE ref.association_id=association.id
                AND ref.generation=association.desired_generation AND ref.page=changed.page)
            OR CAST('''+closing+' AS BIGINT)=changed.page OR '+support_match+')'
    lead=repo._json_field(db,'inspection.payload','lead_pdf','document','sha256')
    return '''SELECT DISTINCT association.workspace_id FROM contest_resources association
        JOIN resource_versions version ON version.resource_key=association.resource_key
          AND version.revision=CAST('''+revision+''' AS BIGINT)
        WHERE version.digest='''+digest+''' AND (association.unit_key='whole' OR '''+changed+''' OR EXISTS (
          SELECT 1 FROM ingestion_unit_validation_refs old JOIN page_validation_requirements required
          ON required.document_sha256=old.document_sha256 WHERE old.association_id=association.id
          AND old.generation=association.desired_generation AND old.policy_id<>required.policy_id))
        UNION SELECT link.workspace_id FROM workspace_record_links link
        JOIN ingestion_inspection_evidence inspection ON inspection.source_id=link.source_id
        AND inspection.record_key=link.record_key AND inspection.record_revision=link.revision
        WHERE '''+lead+'='+digest


def dispatch_validation_changes(repo, limit=8, batch_size=32):
    """Advance each due event once, allowing failures to yield to unrelated documents."""
    if type(limit) is not int or not 1<=limit<=32 or type(batch_size) is not int or not 1<=batch_size<=32:
        raise ValueError('Invalid validation delivery budget')
    now=int(time.time())
    try:
        _repair_alias_targets(repo,batch_size)
    except IngestionContention:
        pass
    _advance_fact_targets(repo,batch_size)
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('validation_outbox_bootstrap','',0) ON CONFLICT DO NOTHING")
        suffix=' FOR UPDATE' if hasattr(db,'raw') else ''
        cursor=db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='validation_outbox_bootstrap'"+suffix).fetchone()[0]
        legacy=db.execute('SELECT id FROM page_validation_outbox WHERE id>? ORDER BY id LIMIT ?',(cursor,limit)).fetchall()
        for item in legacy:
            db.execute("INSERT INTO page_validation_deliveries(event_id,phase,cursor,updated_at) VALUES (?,'workspaces','',?) ON CONFLICT DO NOTHING",(item['id'],now))
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='validation_outbox_bootstrap'",
            (legacy[-1]['id'] if len(legacy)==limit else '~',now))
        rows=db.execute("SELECT event_id FROM page_validation_deliveries WHERE phase<>'complete' AND retry_after<=? ORDER BY updated_at,event_id LIMIT ?",(now,limit)).fetchall()
    for row in rows:
        with _delivery_lock(repo,row['event_id']) as acquired:
            if not acquired:
                continue
            try:
                _advance_delivery(repo,row['event_id'],batch_size)
            except (RouteChanged,IngestionContention,ValueError) as error:
                with transaction(repo) as db:
                    db.execute('UPDATE page_validation_deliveries SET retry_after=?,last_error=?,updated_at=? WHERE event_id=?',
                        (now+5 if isinstance(error,IngestionContention) else now+30,type(error).__name__+': '+str(error)[:500],now,row['event_id']))
    return []


def _advance_delivery(repo, event_id, limit):
    with transaction(repo) as db:
        suffix=' FOR UPDATE OF delivery' if hasattr(db,'raw') else ''
        row=db.execute('''SELECT delivery.*,decision.document_sha256,decision.page FROM page_validation_deliveries delivery
            JOIN page_validation_outbox event ON event.id=delivery.event_id
            JOIN page_validation_decisions decision ON decision.id=event.decision_id WHERE delivery.event_id=?'''+suffix,(event_id,)).fetchone()
        if row is None or row['phase']=='complete':
            return
        if row['phase']=='workspaces':
            return _scan_workspaces(db,repo,row,limit)
        event=dict(row)
    if event['phase']=='facts':
        _scan_facts(repo,event,limit)
    else:
        _scan_indexes(repo,event,limit)


def _scan_workspaces(db,repo,event,limit):
    query=affected_workspace_query(repo,db)
    rows=db.execute('SELECT workspace_id FROM ('+query+') affected WHERE workspace_id>? ORDER BY workspace_id LIMIT ?',
        (event['document_sha256'],event['page'],event['document_sha256'],event['cursor'],limit)).fetchall()
    ids=[row['workspace_id'] for row in rows]
    from .page_validation_replay_state import validation_stamp
    stamp=validation_stamp(db,event['document_sha256']) if ids else None
    if ids:
        try_lock_admission_pool(db)
        lock_workspace_plan(db,workspace_plan(db,ids))
    for workspace in sorted({canonical_workspace(db,value) for value in ids}):
        if db.execute('SELECT 1 FROM page_validation_projection_targets WHERE event_id=? AND workspace_id=?',(event['event_id'],workspace)).fetchone():
            continue
        previous=db.execute('SELECT target_generation FROM page_validation_workspace_versions WHERE workspace_id=? AND document_sha256=? AND stamp=?',
            (workspace,event['document_sha256'],stamp['policy_id']+':'+stamp['stamp'])).fetchone() if stamp is not None else None
        if previous is None:
            generation=db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1
                RETURNING desired_generation''',(workspace,)).fetchone()[0]
            if stamp is not None:
                db.execute('INSERT INTO page_validation_workspace_versions VALUES (?,?,?,?)',(workspace,event['document_sha256'],stamp['policy_id']+':'+stamp['stamp'],generation))
        else:
            generation=previous['target_generation']
        published=db.execute('SELECT MAX(required_published_revision) FROM page_validation_projection_targets WHERE workspace_id=? AND target_generation=?',(workspace,generation)).fetchone()[0]
        db.execute('INSERT INTO page_validation_projection_targets VALUES (?,?,?,?)',(event['event_id'],workspace,generation,published))
    _checkpoint(db,event,'facts' if len(rows)<limit else 'workspaces','' if len(rows)<limit else ids[-1])


def _scan_indexes(repo,event,limit):
    with repo.connection() as db:
        rows=db.execute('''SELECT edition.* FROM gazette_indexing edition JOIN resource_versions version
            ON version.resource_key=edition.resource_key AND version.revision=edition.raw_revision
            WHERE version.digest=? AND edition.id>? ORDER BY edition.id LIMIT ?''',
            (event['document_sha256'],event['cursor'],limit)).fetchall()
    for index in rows:
        _replay_index(repo,dict(index))
        with transaction(repo) as db:
            db.execute('INSERT INTO page_validation_index_targets VALUES (?,?) ON CONFLICT DO NOTHING',(event['event_id'],index['id']))
            _checkpoint(db,event,'indexes',index['id'])
    with transaction(repo) as db:
        if len(rows)<limit:
            _checkpoint(db,event,'complete','')


def _replay_index(repo,index):
    from .page_validation_replay_state import validation_stamp
    from .ingestion_gazette import register_edition, schedule_edition
    from .ingestion_gazette_replay import start_eligible_replay
    from .ingestion_gazette_repair import replay_empty_edition
    from .ingestion_storage import encode
    edition=json.loads(index['payload'])
    with transaction(repo) as db:
        current_index=db.execute('SELECT * FROM gazette_indexing WHERE id=?',(index['id'],)).fetchone()
        edition=json.loads(current_index['payload'])
        from .ingestion_routes import capture_routes
        fence=capture_routes(db,['shared-resources','source:'+edition['source_id']],'v2')
        stamp=validation_stamp(db,edition['document']['sha256'])
        if edition.get('validation_replay')==stamp and edition.get('repair_replay_pending') and edition['_ingestion_fence']==fence:
            return
        row=db.execute('SELECT state FROM gazette_replay_events WHERE index_id=?',(index['id'],)).fetchone()
        if row is not None and row['state']!='complete':
            raise IngestionContention('Prior validation replay is retracting evidence')
    current=register_edition(repo,edition['source_id'],edition['record_key'],index['resource_key'],index['raw_revision'],index['partition_key'],lane=edition.get('lane','current'))
    if current is None:
        return
    with transaction(repo) as db:
        row=db.execute('SELECT * FROM gazette_indexing WHERE id=?',(current,)).fetchone()
        edition=json.loads(row['payload'])
        edition['waiting_reason']='page_validation_changed'
        db.execute("UPDATE gazette_indexing SET state='partial',payload=? WHERE id=?",(encode(edition),current))
    if start_eligible_replay(repo,current,validation_trigger=True):
        return
    # With no acts or peers there is nothing to retract; replay still uses cached decisions.
    with transaction(repo) as db:
        row=db.execute('SELECT * FROM gazette_indexing WHERE id=?',(current,)).fetchone()
        edition=json.loads(row['payload'])
        edition['cursor']=None
        if not replay_empty_edition(db,repo,row,edition,validation_trigger=True):
            raise IngestionContention('Validation replay awaits a publication owner')
    schedule_edition(repo,current)


def _checkpoint(db,event,phase,cursor):
    db.execute('UPDATE page_validation_deliveries SET phase=?,cursor=?,last_error=NULL,retry_after=0,updated_at=? WHERE event_id=?',
        (phase,cursor,int(time.time()),event['event_id']))


def _repair_alias_targets(repo,limit):
    with transaction(repo) as db:
        rows=db.execute('''SELECT target.* FROM page_validation_projection_targets target
            JOIN contest_workspaces workspace ON workspace.id=target.workspace_id
            WHERE workspace.canonical_id IS NOT NULL ORDER BY target.event_id,target.workspace_id LIMIT ?''',(limit,)).fetchall()
        ids=sorted({row['workspace_id'] for row in rows})
        if ids:
            try_lock_admission_pool(db)
            lock_workspace_plan(db,workspace_plan(db,ids))
        for row in rows:
            root=canonical_workspace(db,row['workspace_id'])
            if not db.execute('SELECT 1 FROM page_validation_projection_targets WHERE event_id=? AND workspace_id=?',(row['event_id'],root)).fetchone():
                generation=db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                    ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1
                    RETURNING desired_generation''',(root,)).fetchone()[0]
                db.execute('INSERT INTO page_validation_projection_targets VALUES (?,?,?,NULL)',(row['event_id'],root,generation))
            db.execute('DELETE FROM page_validation_projection_targets WHERE event_id=? AND workspace_id=?',(row['event_id'],row['workspace_id']))


def _scan_facts(repo,event,limit):
    with transaction(repo) as db:
        revision=repo._json_field(db,'association.desired_input','raw_revision')
        rows=db.execute('''SELECT association.id FROM contest_resources association
            JOIN resource_versions version ON version.resource_key=association.resource_key
            AND version.revision=CAST('''+revision+''' AS BIGINT)
            WHERE association.unit_key='whole' AND version.digest=? AND association.id>?
            ORDER BY association.id LIMIT ?''',(event['document_sha256'],event['cursor'],limit)).fetchall()
        for row in rows:
            db.execute('INSERT INTO page_validation_fact_targets(association_id,updated_at) VALUES (?,?) ON CONFLICT DO NOTHING',(row['id'],int(time.time())))
        _checkpoint(db,event,'indexes' if len(rows)<limit else 'facts','' if len(rows)<limit else rows[-1]['id'])


def _advance_fact_targets(repo,limit):
    from .ingestion_fact_refresh import _refresh_association
    from .ingestion_fact_policy import fact_policy
    with repo.connection() as db:
        rows=db.execute('SELECT association_id FROM page_validation_fact_targets WHERE retry_after<=? ORDER BY updated_at,association_id LIMIT ?',(int(time.time()),limit)).fetchall()
    if not rows:
        return
    policy=fact_policy(repo)['version']
    for row in rows:
        try:
            _refresh_association(repo,row['association_id'],policy)
        except (RouteChanged,IngestionContention,ValueError) as error:
            with transaction(repo) as db:
                db.execute('UPDATE page_validation_fact_targets SET retry_after=?,last_error=?,updated_at=? WHERE association_id=?',
                    (int(time.time())+30,type(error).__name__+': '+str(error)[:500],int(time.time()),row['association_id']))
        else:
            with transaction(repo) as db:
                db.execute('DELETE FROM page_validation_fact_targets WHERE association_id=?',(row['association_id'],))
