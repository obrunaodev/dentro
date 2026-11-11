"""Exercise durable validation-event delivery with real storage and worker boundaries."""
import json
import os
import unittest
from unittest.mock import patch
from datetime import datetime

import test_ingestion_contracts as contracts
import test_ingestion_facts as facts
import test_ingestion_validation_consumers as consumers
import test_ingestion_validated_pages as selected
from app.page_validation_store import retain_decision,retain_policy,retain_candidate
from app.page_validation_jobs import enqueue_validation
from app.ingestion_routes import capture_routes,set_route
from app.ingestion_storage import identity
from app.page_validation_delivery import dispatch_validation_changes
from app.ingestion_replay_guard import pending_replay_workspaces
from app.ingestion_facts import extract_page_facts
from app.ingestion_projection import dispatch_workspace_projections,project_workspace


def event_for(repo,digest,source,page=1,outcome='rejected',policy=None,reuse=False):
    with repo.connection() as db:
        document=json.loads(db.execute('SELECT payload FROM resource_versions WHERE digest=? LIMIT 1',(digest,)).fetchone()[0])
        native=db.execute("SELECT id FROM page_validation_candidates WHERE document_sha256=? AND page=? AND stage='native' LIMIT 1",(digest,page)).fetchone()[0]
        if policy is None:
            policy=db.execute('SELECT policy_id FROM page_validation_requirements WHERE document_sha256=?',(digest,)).fetchone()[0]
        current=db.execute('SELECT generation,decision_id,candidate_id FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',(digest,page,policy)).fetchone()
        generation=current[0] if current else 0
        record=db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=? ORDER BY record_key LIMIT 1',(source,)).fetchone()
        fence=capture_routes(db,['shared-resources','source:'+source],'v2')
    request=enqueue_validation(repo,native,policy,{'selection_generation':generation,'native_candidate_id':native,
        'document':document,'record_key':record['record_key'],'record_revision':record['revision']},fence,source)
    with repo.connection() as db:
        count=db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0]
        decision=current['decision_id'] if reuse else retain_decision(db,native,policy,[{'role':'fixture-event','ordinal':count,'kind':'candidate','id':native}],outcome,'fixture transition',{})
        db.execute('''INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?) ON CONFLICT(document_sha256,page,policy_id)
            DO UPDATE SET generation=excluded.generation,candidate_id=excluded.candidate_id,decision_id=excluded.decision_id''',
            (digest,page,policy,generation+1,current['candidate_id'] if reuse else native,decision))
        event=identity({'request':request,'generation':1})
        db.execute('INSERT INTO page_validation_outbox VALUES (?,?,1,?) ON CONFLICT DO NOTHING',(event,request,decision))
        import time
        db.execute("INSERT INTO page_validation_deliveries(event_id,phase,cursor,updated_at) VALUES (?,'workspaces','',?) ON CONFLICT DO NOTHING",(event,int(time.time())))
        db.execute("UPDATE worker_jobs SET state='succeeded' WHERE job_key=?",('page-validation:'+request,))
        db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
        db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
    return event


def publish_ready(repo,queue):
    import tempfile
    import time
    from app.catalog_projection import dispatch_catalog,publish_catalog
    with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
        path=directory+'/catalog.json'
        dispatch_catalog(repo,path,int(time.time()))
        job=queue.claim(['catalog_publish'])
        if job is None:
            raise AssertionError('Expected a catalog publisher after reprojection')
        result=publish_catalog(repo,job,path)
        if 'snapshot_id' not in result:
            raise AssertionError(result)


class FactDeliverySQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=facts.FactsAssertions.prepare
    record=facts.FactsAssertions.record
    retain=facts.FactsAssertions.retain
    job=facts.FactsAssertions.job
    workspace=facts.FactsAssertions.workspace
    pending=facts.FactsAssertions.pending
    extracted=facts.FactsAssertions.extracted

    def test_interrupted_workspace_scan_rolls_back_targets_and_resumes_once(self):
        from contextlib import contextmanager
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        event=event_for(self.repo,digest,self.source)
        with self.repo.connection() as db:
            baseline=[dict(row) for row in db.execute('SELECT * FROM ingestion_projection_requests ORDER BY workspace_id')]
        original=self.repo.connection
        class FailingConnection:
            def __init__(self,db):self.db=db
            def __getattr__(self,name):return getattr(self.db,name)
            def execute(self,query,parameters=()):
                result=self.db.execute(query,parameters)
                if query.startswith('INSERT INTO page_validation_projection_targets'):
                    raise RuntimeError('Injected storage interruption after target insertion')
                return result
        @contextmanager
        def interrupted():
            with original() as db:yield FailingConnection(db)
        with patch.object(self.repo,'connection',side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError,'Injected storage interruption'):
                dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone()[0],0)
            self.assertEqual([dict(row) for row in db.execute('SELECT * FROM ingestion_projection_requests ORDER BY workspace_id')],baseline)
            row=db.execute('SELECT phase,cursor FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()
            self.assertEqual((row['phase'],row['cursor']),('workspaces',''))
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            target=dict(db.execute('SELECT * FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone())
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            targets=[dict(row) for row in db.execute('SELECT * FROM page_validation_projection_targets WHERE event_id=?',(event,))]
            self.assertEqual(targets,[target])

    def test_rejection_fences_then_projects_without_reextracting_and_is_idempotent(self):
        self.extracted(2)
        digest,_,_=selected.select_pages(self.repo,[(1,'native'),(2,'native')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
            turns=db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        event=event_for(self.repo,digest,self.source)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace,'workspace']),{workspace})
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            generation=db.execute('SELECT target_generation FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone()[0]
        dispatch_validation_changes(self.repo,batch_size=1)
        for _ in range(4):
            dispatch_validation_changes(self.repo,batch_size=1)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),{workspace})
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            dispatch_workspace_projections(self.repo,{self.source})
            job=self.queue.claim(['ingestion_project'])
            self.assertIsNotNone(job)
            project_workspace(self.repo,job,datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),{workspace})
        publish_ready(self.repo,self.queue)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),set())
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT phase FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()[0],'complete')
            self.assertEqual(db.execute('SELECT target_generation FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone()[0],generation)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],turns)

    def test_legacy_outbox_bootstrap_is_bounded_and_new_events_are_not_lost(self):
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        event_for(self.repo,digest,self.source,outcome='accepted')
        event_for(self.repo,digest,self.source,outcome='accepted',reuse=True)
        with self.repo.connection() as db:
            db.execute('DELETE FROM page_validation_deliveries')
        dispatch_validation_changes(self.repo,limit=1,batch_size=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_deliveries').fetchone()[0],1)
        dispatch_validation_changes(self.repo,limit=1,batch_size=1)
        dispatch_validation_changes(self.repo,limit=1,batch_size=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='validation_outbox_bootstrap'").fetchone()[0],'~')
        latest=event_for(self.repo,digest,self.source,outcome='accepted',reuse=True)
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM page_validation_deliveries WHERE event_id=?',(latest,)).fetchone())

    def test_additive_schema_reapply_preserves_event_and_selection(self):
        from app.page_validation_schema import UNIT_SCHEMA
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        event=event_for(self.repo,digest,self.source)
        with self.repo.connection() as db:
            for _ in range(2):
                db.raw.execute(UNIT_SCHEMA) if hasattr(db,'raw') else db.executescript(UNIT_SCHEMA)
            self.assertIsNotNone(db.execute('SELECT 1 FROM page_validation_outbox WHERE id=?',(event,)).fetchone())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_selections').fetchone()[0],1)

    def test_projection_resumes_publication_after_backend_only_pass(self):
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        event_for(self.repo,digest,self.source)
        for _ in range(4):
            dispatch_validation_changes(self.repo)
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        dispatch_workspace_projections(self.repo,{self.source})
        project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),{workspace})
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture publication resumed'})
        dispatch_workspace_projections(self.repo,{self.source})
        job=self.queue.claim(['ingestion_project'])
        self.assertIsNotNone(job)
        project_workspace(self.repo,job,datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        publish_ready(self.repo,self.queue)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),set())

    def test_unfiltered_snapshot_cannot_bypass_pending_validation(self):
        import tempfile
        from app.snapshot import export_snapshot
        from app.ingestion_routes import RouteChanged
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        event_for(self.repo,digest,self.source)
        with tempfile.TemporaryDirectory() as directory,self.assertRaisesRegex(RouteChanged,'validation replay'):
            export_snapshot(self.repo,directory+'/catalog.json',records=[])

    def test_acceptance_wakes_cached_facts_without_selected_source_dispatch(self):
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        event_for(self.repo,digest,self.source,outcome='accepted')
        for _ in range(4):
            dispatch_validation_changes(self.repo)
        job=self.queue.claim(['ingestion_facts'])
        self.assertIsNotNone(job)
        self.assertEqual(extract_page_facts(self.repo,job).outcome,'facts_complete')

    def test_independent_official_document_survives_rejection_and_reprojection(self):
        from app.ingestion_admission import admit_record
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        from app.ingestion_extraction import reconcile_pdf
        from test_ingestion_gazette import edition_pdf
        import hashlib
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        record,=self.retain(self.record('independent',document_url='https://cdn.example.net/independent.pdf'))
        admit_record(self.repo,self.job(record))
        body=edition_pdf([['Quadro de cargos e vagas','Cargo: Analista de informatica',
            'Regime estatutario. Local de trabalho: AA.','As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.',
            'Documento oficial independente.']])
        independent=hashlib.sha256(body).hexdigest()
        with patch('app.ingestion_downloads.fetch',return_value=body):
            download_owned_resource(self.repo,self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        selected.select_pages(self.repo,[(1,'native')],independent)
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources LIMIT 1').fetchone()[0]
        event_for(self.repo,digest,self.source)
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(4):
                dispatch_validation_changes(self.repo)
            dispatch_workspace_projections(self.repo,{self.source})
            project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),{workspace})
        publish_ready(self.repo,self.queue)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace]),set())
        with self.repo.connection() as db:
            payload=json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',(workspace,)).fetchone()[0])
            proofs=[proof for role in payload['facts']['roles'] for proof in role['evidence']['is_it']]
            self.assertTrue(proofs)
            self.assertEqual({proof['sha256'] for proof in proofs},{independent})

    def test_duplicate_semantic_events_do_not_amplify_projection_jobs(self):
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        first=event_for(self.repo,digest,self.source,outcome='accepted')
        dispatch_validation_changes(self.repo)
        second=event_for(self.repo,digest,self.source,outcome='accepted',reuse=True)
        dispatch_validation_changes(self.repo)
        with self.repo.connection() as db:
            a=db.execute('SELECT target_generation FROM page_validation_projection_targets WHERE event_id=?',(first,)).fetchone()[0]
            b=db.execute('SELECT target_generation FROM page_validation_projection_targets WHERE event_id=?',(second,)).fetchone()[0]
            self.assertEqual(a,b)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_workspace_versions').fetchone()[0],1)

    def test_pending_policy_is_masked_before_first_decision_event(self):
        self.extracted()
        digest,_,ids=selected.select_pages(self.repo,[(1,'native')])
        with self.repo.connection() as db:
            document=json.loads(db.execute('SELECT payload FROM resource_versions WHERE digest=?',(digest,)).fetchone()[0])
            record=db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=? ORDER BY record_key LIMIT 1',(self.source,)).fetchone()
            policy=retain_policy(db,'new-policy','d'*64,'fixture')
            workspace=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
            fence=capture_routes(db,['shared-resources','source:'+self.source],'v2')
        enqueue_validation(self.repo,ids[1][0],policy,{'selection_generation':0,'native_candidate_id':ids[1][0],
            'document':document,'record_key':record['record_key'],'record_revision':record['revision']},fence,self.source)
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace,'workspace']),{workspace})

    def test_alias_target_moves_to_canonical_workspace_after_interrupted_scan(self):
        self.extracted()
        digest,_,_=selected.select_pages(self.repo,[(1,'native')])
        event=event_for(self.repo,digest,self.source)
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            target=db.execute('SELECT * FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone()
            # The merge service owns the full transfer; this fixture isolates its durable alias result.
            db.execute("UPDATE contest_workspaces SET canonical_id='workspace' WHERE id=?",(target['workspace_id'],))
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            rows=db.execute('SELECT workspace_id FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchall()
            self.assertEqual([row['workspace_id'] for row in rows],['workspace'])
        self.assertEqual(pending_replay_workspaces(self.repo,[target['workspace_id'],'workspace']),{target['workspace_id'],'workspace'})


class GazetteDeliverySQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=consumers.GazetteDecisionSQLite.prepare
    act=consumers.GazetteDecisionSQLite.act
    selected_edition=consumers.GazetteDecisionSQLite.selected_edition
    run_turn=consumers.GazetteDecisionSQLite.run_turn
    admit_all=consumers.GazetteDecisionSQLite.admit_all

    def test_rejected_selection_starts_safe_cached_replay_and_stamps_release(self):
        digest,_,_=self.selected_edition()
        self.run_turn()
        self.admit_all()
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        event=event_for(self.repo,digest,self.source)
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(3):
                dispatch_validation_changes(self.repo)
        with self.repo.connection() as db:
            replay=db.execute('SELECT * FROM gazette_replay_events WHERE index_id=?',(self.index,)).fetchone()
            self.assertIsNotNone(replay)
            self.assertEqual(replay['state'],'scanning')
            edition=json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?',(self.index,)).fetchone()[0])
            self.assertIn('validation_replay',edition)
            self.assertEqual(db.execute('SELECT phase FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()[0],'complete')

    def test_paused_source_yields_to_unrelated_event_and_resumes(self):
        from app.ingestion_resources import register_resource,record_version
        digest,policy,_=self.selected_edition()
        self.run_turn()
        self.admit_all()
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        event=event_for(self.repo,digest,self.source)
        other='f'*64
        resource=register_resource(self.repo,self.source,'https://publisher.example.org/unrelated.pdf')
        record_version(self.repo,resource,{'sha256':other,'archive_key':'fixture/'+other,'media_type':'application/pdf','url':'https://publisher.example.org/unrelated.pdf'})
        with self.repo.connection() as db:
            retain_candidate(db,other,1,'native',{'page':1,'text':'Independent event fixture.'},'fixture','c'*64)
        independent=event_for(self.repo,other,self.source,policy=policy)
        with self.repo.connection() as db:
            epoch=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',('source:'+self.source,)).fetchone()[0]
        set_route(self.repo,'source:'+self.source,'paused',epoch,{'reason':'fixture pause'})
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(4):
                dispatch_validation_changes(self.repo)
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT phase FROM page_validation_deliveries WHERE event_id=?',(independent,)).fetchone()[0],'complete')
                blocked=db.execute('SELECT phase,last_error FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()
                self.assertEqual(blocked['phase'],'indexes')
                self.assertIn('RouteChanged',blocked['last_error'])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0],0)
            set_route(self.repo,'source:'+self.source,'v2',epoch+1,{'reason':'fixture resume'})
            with self.repo.connection() as db:
                db.execute('UPDATE page_validation_deliveries SET retry_after=0 WHERE event_id=?',(event,))
            dispatch_validation_changes(self.repo)
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM gazette_replay_events').fetchone())
            self.assertEqual(db.execute('SELECT phase FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()[0],'complete')

    def test_revoked_source_cannot_start_replay_until_official_authority_is_restored(self):
        from app.source_registry import SourceRegistry
        digest,_,_=self.selected_edition()
        self.run_turn()
        self.admit_all()
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        event=event_for(self.repo,digest,self.source)
        registry=SourceRegistry(self.repo)
        entry=registry.get(self.source)
        entry['authority_status']='rejected'
        registry.revise(entry,entry['revision'],'fixture revocation')
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(3):
                dispatch_validation_changes(self.repo)
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0],0)
                self.assertIn('RouteChanged',db.execute('SELECT last_error FROM page_validation_deliveries WHERE event_id=?',(event,)).fetchone()[0])
            entry=registry.get(self.source)
            entry['authority_status']='approved'
            registry.revise(entry,entry['revision'],'fixture restored official evidence')
            with self.repo.connection() as db:
                db.execute('UPDATE page_validation_deliveries SET retry_after=0 WHERE event_id=?',(event,))
            dispatch_validation_changes(self.repo)
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM gazette_replay_events').fetchone())

    def test_changed_boundary_rebuilds_narrower_unit_and_resumes_idempotently(self):
        from app.ingestion_page_cache import obtain_native_batch,retain_native_batch
        from app.ingestion_gazette_replay import advance_replay
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_workspace_text import owned_text_batch
        from app.ingestion_routes import RouteChanged
        self.prepare([self.act()[:-1],['Administrative continuation with enough readable words for the original publication.','END A1']])
        with self.repo.connection() as db:
            document=json.loads(db.execute('SELECT payload FROM resource_versions LIMIT 1').fetchone()[0])
        batch=obtain_native_batch(self.repo,document,1,2,20)
        with self.repo.connection() as db:retain_native_batch(db,document['sha256'],batch)
        digest,policy,_=selected.select_pages(self.repo,[(1,'native'),(2,'native')])
        self.run_turn();self.admit_all()
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            old=dict(db.execute('SELECT * FROM contest_resources').fetchone())
            self.assertEqual(json.loads(old['desired_input'])['context']['unit_locator']['end']['page'],2)
            old_workspaces=db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0]
            native=json.loads(db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=1 AND stage='native'",(digest,)).fetchone()[0])
            native['text']+='\nEND A1'
            candidate=retain_candidate(db,digest,1,'native',native,'corrected-boundary-fixture','e'*64)
            decision=retain_decision(db,candidate,policy,[],'accepted','corrected boundary fixture',{})
            db.execute('UPDATE page_validation_selections SET candidate_id=?,decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1 AND policy_id=?',(candidate,decision,digest,policy))
        event=event_for(self.repo,digest,self.source,outcome='accepted',reuse=True)
        with self.assertRaises(RouteChanged):owned_text_batch(self.repo,old['workspace_id'],old['id'])
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            dispatch_validation_changes(self.repo,batch_size=1)
            # A new repository instance resumes the durable cursor after interruption.
            self.repo=type(self.repo)(self.repo.database_url if hasattr(self.repo,'database_url') else self.repo.path)
            from app.job_queue import JobQueue
            self.queue=JobQueue(self.repo)
            for _ in range(5):dispatch_validation_changes(self.repo,batch_size=1)
            advance_replay(self.repo,self.index,limit=1)
            advance_replay(self.repo,self.index,limit=1)
            dispatch_workspace_projections(self.repo,{self.source})
            project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
            self.assertTrue(advance_replay(self.repo,self.index))
            with patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('Replay must reuse retained selections')):
                self.run_turn()
            self.admit_all()
            reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
            extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
            with self.repo.connection() as db:
                current=dict(db.execute('SELECT * FROM contest_resources').fetchone())
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0],1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0],old_workspaces)
                self.assertEqual(current['workspace_id'],old['workspace_id'])
                self.assertEqual(current['desired_generation'],current['applied_generation'])
                self.assertGreater(current['desired_generation'],old['desired_generation'])
                self.assertEqual(json.loads(current['desired_input'])['context']['unit_locator']['end']['page'],1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts WHERE association_id=? AND generation=?',(current['id'],current['desired_generation'])).fetchone()[0],1)
            self.assertEqual([p['page'] for p in owned_text_batch(self.repo,current['workspace_id'],current['id'])['pages']],[1])
            for _ in range(3):dispatch_validation_changes(self.repo,batch_size=1)
            self.assertFalse(advance_replay(self.repo,self.index))
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT desired_generation FROM contest_resources WHERE id=?',(current['id'],)).fetchone()[0],current['desired_generation'])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0],1)

    def test_changed_page_replays_69_cached_pages_without_native_extraction(self):
        from app.ingestion_page_cache import obtain_native_batch,retain_native_batch
        from app.ingestion_gazette import schedule_edition
        from app.ingestion_gazette_replay import advance_replay
        lines=['Texto administrativo suficientemente extenso para uma leitura nativa segura.']
        self.prepare([lines]*68+[self.act()])
        with self.repo.connection() as db:
            document=json.loads(db.execute('SELECT payload FROM resource_versions LIMIT 1').fetchone()[0])
        for first in range(1,70,8):
            batch=obtain_native_batch(self.repo,document,first,8,20)
            with self.repo.connection() as db:
                retain_native_batch(db,document['sha256'],batch)
        selected.select_pages(self.repo,[(number,'native') for number in range(1,70)],document['sha256'])
        for _ in range(9):
            self.run_turn()
        self.admit_all()
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        event_for(self.repo,document['sha256'],self.source)
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(3):
                dispatch_validation_changes(self.repo)
            advance_replay(self.repo,self.index)
            dispatch_workspace_projections(self.repo,{self.source})
            project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
            self.assertTrue(advance_replay(self.repo,self.index))
            with patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('unchanged pages must stay cached')):
                for _ in range(9):
                    self.run_turn()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0],69)
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages WHERE page=1').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_page_validation_refs WHERE generation=2').fetchone()[0],68)

    def test_large_peer_group_stages_only_32_and_resumes(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import advance_replay
        digest,_,_=self.selected_edition()
        self.run_turn()
        self.admit_all()
        for number in range(35):
            register_edition(self.repo,self.source,self.record['record_key'],self.resource,1,'peer:'+str(number))
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        event_for(self.repo,digest,self.source)
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(3):
                dispatch_validation_changes(self.repo)
            with self.repo.connection() as db:
                owner=db.execute('SELECT index_id FROM gazette_replay_groups').fetchone()[0]
            advance_replay(self.repo,owner)
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members').fetchone()[0],32)
                self.assertEqual(db.execute('SELECT phase FROM gazette_replay_groups').fetchone()[0],'staging')
            advance_replay(self.repo,owner)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members').fetchone()[0],35)
            self.assertEqual(db.execute('SELECT phase FROM gazette_replay_groups').fetchone()[0],'staged')

    def test_changed_selection_before_release_prevents_old_replay(self):
        from app.ingestion_gazette_replay import advance_replay
        digest,_,_=self.selected_edition()
        self.run_turn()
        set_route(self.repo,'catalog-publication','v2',0,{'reason':'fixture'})
        self.admit_all()
        event_for(self.repo,digest,self.source)
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            for _ in range(3):
                dispatch_validation_changes(self.repo)
            advance_replay(self.repo,self.index)
            dispatch_workspace_projections(self.repo,{self.source})
            project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
            event_for(self.repo,digest,self.source,outcome='accepted')
            self.assertFalse(advance_replay(self.repo,self.index))
        with self.repo.connection() as db:
            event=db.execute('SELECT replay_allowed,state FROM gazette_replay_events WHERE index_id=?',(self.index,)).fetchone()
            self.assertEqual(event['replay_allowed'],0)
            self.assertEqual(event['state'],'complete')
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?',(self.index,)).fetchone()[0],'partial')

    def test_changed_selection_during_large_group_release_keeps_peers_stopped(self):
        from app.ingestion_gazette_replay import advance_replay
        from app.ingestion_gazette_group import release_group
        self.test_large_peer_group_stages_only_32_and_resumes()
        with self.repo.connection() as db:
            owner=db.execute('SELECT index_id FROM gazette_replay_groups').fetchone()[0]
            digest=db.execute('SELECT document_sha256 FROM page_validation_requirements').fetchone()[0]
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            advance_replay(self.repo,owner)
            dispatch_workspace_projections(self.repo,{self.source})
            project_workspace(self.repo,self.queue.claim(['ingestion_project']),datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
            self.assertTrue(advance_replay(self.repo,owner))
            event_for(self.repo,digest,self.source,outcome='accepted')
            self.assertTrue(release_group(self.repo,owner))
            self.assertTrue(release_group(self.repo,owner))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members member JOIN gazette_indexing peer ON peer.id=member.peer_id WHERE peer.state<>?',('partial',)).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT phase FROM gazette_replay_groups').fetchone()[0],'complete')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class FactDeliveryPostgres(FactDeliverySQLite):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class GazetteDeliveryPostgres(GazetteDeliverySQLite):
    repository=contracts.IngestionPostgresTest.repository


class DecisionReuseSQLite(unittest.TestCase):
    def test_same_quality_from_another_source_reuses_decision_evidence(self):
        import test_page_validation_jobs as jobs
        from app.page_validation_jobs import commit_validation
        from app.job_queue import JobQueue
        kind=jobs.ValidationPostgresCommitTest if getattr(self,'postgres',False) else jobs.ValidationCommitTest
        case=kind('test_atomic_commit_and_expired_duplicate')
        self.addCleanup(case.doCleanups)
        case.setUp()
        commit_validation(case.repo,case.job,case.expected,case.proposal,case.dependencies)
        with case.repo.connection() as db:
            first=db.execute('SELECT decision_id FROM page_validation_selections').fetchone()[0]
        validator=case.repo.database_url if self.postgres else None
        if self.postgres:
            case.repo.database_url=case.owner_url
        set_route(case.repo,'source:peer','v2',0,{'reason':'fixture'})
        with case.repo.connection() as db:
            db.execute("INSERT INTO discovery_records VALUES ('peer','record',1,'publication','{}','pending','{}',NULL,0)")
            fence=capture_routes(db,['shared-resources','source:peer'],'v2')
        snapshot={**json.loads(case.expected['snapshot'])['input'],'selection_generation':1}
        if self.postgres:
            case.repo.database_url=case.application_url
        key=enqueue_validation(case.repo,case.expected['candidate_id'],case.expected['policy_id'],snapshot,fence,'peer')
        if self.postgres:
            case.repo.database_url=validator
        job=JobQueue(case.repo).claim(['ingestion_validation'])
        with case.repo.connection() as db:
            expected=dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
        commit_validation(case.repo,job,expected,case.proposal,case.dependencies)
        with case.repo.connection() as db:
            self.assertEqual(db.execute('SELECT decision_id FROM page_validation_selections').fetchone()[0],first)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_evidence').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],2)
    postgres=False


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class DecisionReusePostgres(DecisionReuseSQLite):
    postgres=True


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class ValidationLockOrderTest(unittest.TestCase):
    def test_record_owner_yields_to_validator_without_inverting_locks(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.page_validation_readers import lock_document_validation,required_policy
        from app.ingestion_storage import IngestionContention
        case=FactDeliveryPostgres('test_acceptance_wakes_cached_facts_without_selected_source_dispatch')
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.extracted()
        digest,_,_=selected.select_pages(case.repo,[(1,'native')])
        locked=Event()
        def validator():
            with case.repo.connection() as db:
                lock_document_validation(db,digest,exclusive=True)
                locked.set()
                db.execute('SELECT revision FROM discovery_records WHERE source_id=? FOR SHARE',(case.source,)).fetchall()
            return True
        with ThreadPoolExecutor(max_workers=1) as pool:
            with case.repo.connection() as db:
                db.execute('SELECT revision FROM discovery_records WHERE source_id=? FOR UPDATE',(case.source,)).fetchall()
                future=pool.submit(validator)
                self.assertTrue(locked.wait(5))
                with self.assertRaises(IngestionContention):
                    required_policy(db,digest)
            self.assertTrue(future.result(timeout=5))
        with case.repo.connection() as db:
            self.assertIsNotNone(required_policy(db,digest))
