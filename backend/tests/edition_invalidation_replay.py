"""Fault-inject changed closing evidence after a real original-source workflow."""
import json
from app.ingestion_routes import RouteChanged
from app.ingestion_facts import extract_page_facts
from app.ingestion_workspace_text import owned_text_batch,workspace_chat_documents
from app.ingestion_storage import transaction
from app.page_validation_store import retain_candidate,retain_decision


def verify_stale_closing(replay):
    repo=replay.repo
    digest=replay.edition['document']['sha256']
    with repo.connection() as db:
        rows=[dict(row) for row in db.execute('SELECT * FROM contest_resources WHERE resource_key=?',(replay.index['resource_key'],))]
        parent=next(row for row in rows if row['unit_key']==replay.parent['unit_key'])
        number=json.loads(parent['desired_input'])['context']['unit_locator']['closing_evidence']['locator']['page']
        selected_row=db.execute('SELECT document_sha256,page,policy_id,generation,candidate_id,decision_id FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',(digest,number,replay.policy)).fetchone()
        selected=tuple(selected_row[key] for key in ('document_sha256','page','policy_id','generation','candidate_id','decision_id'))
        original_count=db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0]
    assert len(workspace_chat_documents(repo,parent['workspace_id'])['documents'])==2
    for fault in ('removed','rejected','replaced'):
        with transaction(repo) as db:
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',(digest,number,replay.policy))
            if fault in ('rejected','replaced'):
                candidate=retain_candidate(db,digest,number,'native',{'page':number,'text':'Altered closing evidence'},'fault-injection','a'*64)
                decision=retain_decision(db,candidate,replay.policy,[{'role':'fault-'+fault,'ordinal':0,'kind':'candidate','id':candidate}],'rejected' if fault=='rejected' else 'accepted','test '+fault,{})
                db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',(digest,number,replay.policy,selected[3]+1,candidate,decision))
        try:
            from app.ingestion_projection import _workspace_facts
            from app.ingestion_fact_policy import fact_policy
            facts,inputs,_=_workspace_facts(repo,parent['workspace_id'],fact_policy(repo)['version'])
            assert facts==[] and inputs==[],'Stale stored facts escaped projection authorization'
            chat=workspace_chat_documents(repo,parent['workspace_id'])
            assert chat['documents']==[] and chat['partial'],chat
            for row in rows:
                try:owned_text_batch(repo,row['workspace_id'],row['id'])
                except RouteChanged:pass
                else:raise AssertionError('Stale owned text escaped authorization')
                target=json.loads(row['desired_input'])
                key='fault:'+fault+':'+row['id']
                replay.queue.enqueue('ingestion_facts',key,{'association_id':row['id'],'source_id':target['source_id'],'_ingestion_fence':target['_ingestion_fence']})
                job=replay.claim_key(key,'ingestion_facts')
                try:extract_page_facts(repo,job)
                except RouteChanged:pass
                else:raise AssertionError('Stale fact extraction escaped authorization')
                replay.queue.finish(job,'Expected fault-injection rejection')
            with repo.connection() as db:assert db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0]==original_count
        finally:
            with transaction(repo) as db:
                db.execute('DELETE FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',(digest,number,replay.policy))
                db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',selected)
        assert len(workspace_chat_documents(repo,parent['workspace_id'])['documents'])==2
        replay.step('stale_closing_fenced_and_restored',fault=fault,associations=len(rows))
