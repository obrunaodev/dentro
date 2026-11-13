import os,json,unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from app.ingestion_downloads import download_owned_resource
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_projection import _workspace_facts
from app.ingestion_fact_policy import fact_policy
from app.ingestion_workspace_text import workspace_chat_documents
from app.document_pipeline import stored_document
from app.assessment import ASSESSMENT_VERSION
from app.page_validation_store import retain_policy,retain_candidate,retain_decision
from app.ingestion_routes import set_route,capture_routes
from app.page_validation_jobs import enqueue_validation,commit_validation
from app.job_queue import LeaseLost
from test_ingestion_gazette import edition_pdf
from test_ingestion_validated_pages import select_pages
import test_legacy_validation_readers as legacy
import test_ingestion_contracts as contracts

TEXT=['Instituto de Pesquisa, torna publico o concurso.',
'EDITAL 01/2026 DE ABERTURA DO CONCURSO PUBLICO. Regime estatutario.',
'Cargo: Analista de Tecnologia da Informacao. Vagas: 2.',
'Local de trabalho: AA. Inscricoes no periodo de 05/11/2026 a 20/11/2026.']

class PublicationCommitTest(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=legacy.LegacyReadersTest.prepare
    record=legacy.LegacyReadersTest.record
    retain=legacy.LegacyReadersTest.retain
    job=legacy.LegacyReadersTest.job
    workspace=legacy.LegacyReadersTest.workspace
    pending=legacy.LegacyReadersTest.pending
    def prepare_case(self):
        records,job=self.pending()
        with patch('app.ingestion_downloads.fetch',return_value=edition_pdf([TEXT,['Independent neighboring evidence about official requirements with sufficient text for native validation.']])):
            download_owned_resource(self.repo,job)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        for _ in range(3):
            job=self.queue.claim(['ingestion_reconcile'])
            if job is None:break
            reconcile_pdf(self.repo,job)
        self.digest,self.policy,self.ids=select_pages(self.repo,[(1,'native'),(2,'native')])
        for _ in range(3):
            job=self.queue.claim(['ingestion_facts'])
            if job is None:break
            extract_page_facts(self.repo,job)
        with self.repo.connection() as db:
            self.workspace_id=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
            epoch=db.execute("SELECT epoch FROM ingestion_routes WHERE id='shared-resources'").fetchone()[0]
        set_route(self.repo,'shared-resources','legacy',epoch,{'reason':'test legacy consumer'})
        with self.repo.connection() as db:
            source_epoch=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',('source:'+self.source,)).fetchone()[0]
        set_route(self.repo,'source:'+self.source,'legacy',source_epoch,{'reason':'legacy source fixture'})
        self.queue.enqueue('document_classification','writer',{'archive_key':self.source+'/'+self.digest})
        self.writer_job=self.queue.claim(['document_classification'])
        self.doc={**stored_document(self.repo,self.digest),'url':'https://publisher.example.org/journal/edital.pdf',
            'sha256':self.digest,'archive_key':self.source+'/'+self.digest,'kind':'edital','media_type':'application/pdf'}
        self.observation={'url':'https://publisher.example.org/journal/contest-test','title':'Concurso publico',
            'institution':'Instituto de Pesquisa','source_definition':self.entry['definition'],'documents':[self.doc]}
        with self.repo.connection() as db:
            if not hasattr(db, "raw"):
                return
        import copy,uuid,subprocess,sys,psycopg
        from psycopg.conninfo import make_conninfo,conninfo_to_dict
        from psycopg import sql
        owner_url=self.repo.database_url
        app_login='p01_app_'+uuid.uuid4().hex
        validator_login='p01_validator_'+uuid.uuid4().hex
        with psycopg.connect(owner_url,autocommit=True) as db:
            for login in (app_login,validator_login):
                db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE').format(sql.Identifier(login)))
        provision=subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py',
            '--application-login',app_login,'--validator-login',validator_login,
            '--schema',conninfo_to_dict(owner_url)['options'].split('=')[1]],
            env={**os.environ,'DATABASE_URL':owner_url},capture_output=True,text=True,timeout=15)
        self.assertEqual(provision.returncode,0,provision.stderr)
        self.owner_repo=copy.copy(self.repo)
        self.validator_repo=copy.copy(self.repo)
        self.validator_repo.database_url=make_conninfo(owner_url,user=validator_login)
        self.repo.database_url=make_conninfo(owner_url,user=app_login)
    def snapshot(self):
        with self.repo.connection() as db:
            raw=db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0]
        facts,inputs,_=_workspace_facts(self.repo,self.workspace_id,fact_policy(self.repo)['version'])
        chat=workspace_chat_documents(self.repo,self.workspace_id)
        return {'raw_facts':raw,'current_facts':len(facts),'chat':chat,
                'catalog':self.repo.public_records()}
    def run_case(self,mode,boundary):
        self.prepare_case()
        reached,resume=Event(),Event()
        original=getattr(self.repo,boundary)
        def gate(*args,**kwargs):
            with self.repo.connection() as connection:
                pids['reader']=connection.execute('SELECT pg_backend_pid()').fetchone()[0]
                reached.set()
                if not resume.wait(30):raise TimeoutError('boundary not released')
            return original(*args,**kwargs)
        def write():
            return self.repo.record_source_run(self.source,{'status':'partial','checked_at':'2026-11-05T12:00:00Z',
                'observations':[self.observation]},job_lease=self.writer_job)
        before=self.snapshot()
        pids={}
        with patch('app.pdf_refresh._extract_archive',side_effect=AssertionError('unexpected extraction')),patch('app.pdf_ocr.recognize_page',side_effect=AssertionError('unexpected OCR')),patch('subprocess.Popen',side_effect=AssertionError('unexpected subprocess/inference')),patch.object(self.repo,boundary,gate),ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(write)
            self.assertTrue(reached.wait(30),'Writer did not reach I/O barrier')
            try:
                with self.repo.connection() as db:
                    pids['mutator']=db.execute('SELECT pg_backend_pid()').fetchone()[0]
                    self.assertNotEqual(pids['reader'],pids['mutator'])
                if mode in ('reject','replace','rotate'):
                    with self.repo.connection() as db:
                        candidate=self.ids[1][0]
                        policy=self.policy
                        if mode=='replace':
                            payload=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(candidate,)).fetchone()[0])
                            payload['text']='Replacement official information without the old role, salary or schedule.'
                            candidate=retain_candidate(db,self.digest,1,'native',payload,'replacement','f'*64)
                        if mode=='rotate':policy=retain_policy(db,'new-policy','d'*64,'probe')
                        record=db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=? ORDER BY record_key LIMIT 1',(self.source,)).fetchone()
                        fence=capture_routes(db,['shared-resources','source:'+self.source],'legacy')
                    key=enqueue_validation(self.repo,candidate,policy,{'selection_generation':0 if mode=='rotate' else 1,
                        'native_candidate_id':self.ids[1][0],'document':self.doc,
                        'record_key':record['record_key'],'record_revision':record['revision']},fence,self.source)
                    validation_job=self.queue.claim(['ingestion_validation'])
                    self.assertEqual(validation_job['payload']['request_id'],key)
                    with self.repo.connection() as db:expected=dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
                    commit_validation(self.validator_repo,validation_job,expected,{'outcome':'accepted' if mode=='replace' else 'rejected','reason':'P01 race transition'},
                        [{'role':'native','ordinal':0,'kind':'candidate','id':self.ids[1][0]}])
                elif mode=='grant':
                    with self.repo.connection() as db:db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?',(self.workspace_id,))
                elif mode=='revoke':
                    publisher=self.registry.get(self.source);publisher['authority_status']='rejected'
                    self.registry.revise(publisher,publisher['revision'],'probe revocation')
                elif mode=='lease':
                    with self.repo.connection() as db:db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(self.writer_job['id'],))
            finally:resume.set()
            try:result=future.result(timeout=45);error=None
            except Exception as exc:result=None;error=type(exc).__name__+': '+str(exc)
        after=self.snapshot()
        acknowledgement=None
        try:self.queue.finish(self.writer_job);acknowledgement='succeeded'
        except LeaseLost:acknowledgement='LeaseLost'
        # Restore only test-fixture read ownership after writer completion to inspect v2 fact selection.
        for route in ('shared-resources','source:'+self.source):
            with self.repo.connection() as db:epoch=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()[0]
            set_route(self.repo,route,'v2',epoch,{'reason':'post-write fact reader probe'})
        facts,_,_=_workspace_facts(self.repo,self.workspace_id,fact_policy(self.repo)['version'])
        after['facts_with_v2_read_owner']=len(facts)
        after['acknowledgement']=acknowledgement
        self.assertNotIn('AssertionError', error or '')
        with self.repo.connection() as db:
            published=db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0]
        if mode not in ('baseline','lease'):self.assertEqual(published,0)
        if mode=='baseline':
            self.assertEqual(len(after['catalog']),1,'baseline must publish once')
            self.assertGreater(after['facts_with_v2_read_owner'],0,'baseline must have current facts')
        if mode=='reject':
            self.assertEqual([p['page'] for d in after['chat']['documents'] for p in d['pages']],[2])
        if mode in ('revoke','grant'):
            self.assertEqual(after['chat']['documents'],[])
        if mode=='rotate':self.assertFalse(any(d['pages'] for d in after['chat']['documents']))
        if mode in ('reject','replace','rotate','revoke','grant'):
            self.assertEqual(after['facts_with_v2_read_owner'],0)
        if mode in ('reject','rotate','revoke','replace','grant'):self.assertFalse(after['catalog'],'changed evidence became current catalog')
        if mode=='lease':
            self.assertIn('LeaseLost',error or '')
            self.assertEqual(acknowledgement,'LeaseLost')
            self.assertFalse(after['catalog'])


    def publish(self):
        with self.repo.connection() as db:
            original=db.execute('SELECT MIN(o.rowid) FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE r.source_id=?',(self.source,)).fetchone()[0]
        return self.repo.record_source_run(self.source,{'status':'partial','checked_at':'2026-11-05T12:00:00Z',
            'collection_mode':'reclassification','reclassified_observation_id':original,
            'target_version':ASSESSMENT_VERSION,'extraction_evidence_revision':'c'*64,
            'extraction_archive_key':self.source+'/'+self.digest,
            'observations':[self.observation]},job_lease=self.writer_job)

    def test_reject_all_after_success_withholds_catalog_and_keeps_history(self):
        from app.catalog_projection import catalog_items
        from app.page_validation_store import retain_decision
        self.prepare_case()
        self.publish()
        self.assertEqual(len(self.repo.public_records()),1)
        item=self.repo.public_records()[0]
        mutation_repo=getattr(self,'owner_repo',self.repo)
        with mutation_repo.connection() as db:
            db.execute('INSERT INTO catalog_records VALUES (?,?,?,?)',(item['id'],1,json.dumps(item),0))
            for page in (1,2):
                decision=retain_decision(db,self.ids[page][0],self.policy,
                    [{'role':'all-rejected','ordinal':page,'kind':'candidate','id':self.ids[page][0]}],
                    'rejected','withdrawn',{})
                db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=?',
                    (decision,self.digest,page))
        self.assertEqual(self.repo.public_records(),[])
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):self.assertEqual(catalog_items(self.repo),[])
        self.assertFalse(any(d['pages'] for d in workspace_chat_documents(self.repo,self.workspace_id)['documents']))
        with self.repo.connection() as db:self.assertGreater(db.execute('SELECT COUNT(*) FROM opportunity_versions').fetchone()[0],0)
        for route in ('shared-resources','source:'+self.source):
            with self.repo.connection() as db:epoch=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()[0]
            set_route(self.repo,route,'v2',epoch,{'reason':'verify current facts after rejection'})
        facts,_,_=_workspace_facts(self.repo,self.workspace_id,fact_policy(self.repo)['version'])
        self.assertEqual(facts,[])

    def test_failure_before_publication_commit_rolls_back_then_retry_coalesces(self):
        self.prepare_case()
        mutation_repo=getattr(self,'owner_repo',self.repo)
        with mutation_repo.connection() as db:
            if hasattr(db,'raw'):
                # A real database trigger simulates failure after the current row write.
                db.execute("CREATE FUNCTION p02_abort() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'p02 crash'; END $$")
                db.execute('CREATE TRIGGER p02_abort BEFORE INSERT ON opportunity_versions FOR EACH ROW EXECUTE FUNCTION p02_abort()')
            else:
                db.execute("CREATE TRIGGER p02_abort BEFORE INSERT ON opportunity_versions BEGIN SELECT RAISE(ABORT,'p02 crash'); END")
        with self.assertRaises(Exception) as failure:self.publish()
        self.assertIn('p02 crash',str(failure.exception))
        self.assertEqual(self.repo.public_records(),[])
        with mutation_repo.connection() as db:
            db.execute('DROP TRIGGER p02_abort'+(' ON opportunity_versions' if hasattr(db,'raw') else ''))
        self.publish()
        self.publish()
        self.assertEqual(len(self.repo.public_records()),1)
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_versions').fetchone()[0],1)

    def test_source_revision_change_even_if_still_approved_refuses_old_read(self):
        self.prepare_case()
        original=self.repo._persist_source_run
        def change(*args,**kwargs):
            entry=self.registry.get(self.source)
            self.registry.revise(entry,entry['revision'],'changed authority metadata')
            return original(*args,**kwargs)
        with patch.object(self.repo,'_persist_source_run',change):self.publish()
        self.assertEqual(self.repo.public_records(),[])

    def test_newer_request_during_processing_is_not_marked_complete(self):
        from app.document_facts import publish_document_facts
        self.prepare_case()
        # Seed a real collection run: reassessment deliberately excludes reclassification-only history.
        self.repo.record_source_run(self.source,{'status':'partial','checked_at':'2026-11-05T12:00:00Z',
            'observations':[self.observation]},job_lease=self.writer_job)
        key=self.source+'/'+self.digest
        with self.repo.connection() as db:
            db.execute('INSERT INTO document_fact_requests(archive_key,job_key,requested_revision,assessment_version,updated_at) VALUES (?,?,?,?,?)',
                (key,'writer','a'*64,1,0))
        original=self.repo._persist_source_run
        def newer(*args,**kwargs):
            with self.repo.connection() as db:
                db.execute('UPDATE document_fact_requests SET requested_revision=? WHERE archive_key=?',('b'*64,key))
            return original(*args,**kwargs)
        with patch.object(self.repo,'_persist_source_run',newer):publish_document_facts(self.repo,self.writer_job)
        with self.repo.connection() as db:
            row=db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests WHERE archive_key=?',(key,)).fetchone()
        self.assertEqual((row['requested_revision'],row['completed_revision']),('b'*64,'a'*64))

    def test_removed_grants_do_not_restore_legacy_permission(self):
        self.prepare_case()
        self.publish()
        self.assertEqual(len(self.repo.public_records()),1)
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_resource_grants WHERE workspace_id=?',(self.workspace_id,))
        self.assertEqual(self.repo.public_records(),[])

    def test_accepted_boolean_cannot_authorize_missing_decision_identity(self):
        from app.legacy_publication_validation import observation_current
        import copy
        self.prepare_case()
        observation=copy.deepcopy(self.observation)
        observation['documents'][0]['pages'][0]['validation']={'accepted':True}
        with self.repo.connection() as db:self.assertFalse(observation_current(db,self.source,observation))
        missing=copy.deepcopy(self.observation)
        missing['documents'][0].pop('archive_key')
        with self.repo.connection() as db:self.assertFalse(observation_current(db,self.source,missing))
        missing['documents'][0].pop('sha256')
        with self.repo.connection() as db:self.assertFalse(observation_current(db,self.source,missing))
        relabelled=copy.deepcopy(self.observation)
        relabelled['documents'][0].update(sha256='e'*64,archive_key=self.source+'/'+'e'*64)
        with self.repo.connection() as db:self.assertFalse(observation_current(db,self.source,relabelled))

    def test_snapshot_publisher_withholds_prepared_record_after_revocation(self):
        import tempfile
        from app.catalog_projection import project_catalog,publish_catalog
        self.prepare_case()
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            self.publish()
            projection=self.queue.claim(['catalog_project'])
            project_catalog(self.repo,projection)
            self.queue.finish(projection)
            with self.repo.connection() as db:
                self.assertIsNotNone(db.execute('SELECT payload FROM catalog_records').fetchone()[0])
                db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?',(self.workspace_id,))
            self.queue.enqueue('catalog_publish','snapshot-after-revoke',{})
            job=self.queue.claim(['catalog_publish'])
            with tempfile.TemporaryDirectory() as folder:
                result=publish_catalog(self.repo,job,folder+'/catalog.json')
            self.assertEqual(result['item_count'],0)

    def test_enrolled_bytes_require_a_known_official_publisher(self):
        from app.legacy_publication_validation import observation_current
        self.prepare_case()
        with self.repo.connection() as db:
            self.assertFalse(observation_current(db,'unregistered-publisher',self.observation))

    def test_cached_projection_is_bound_to_the_observation_and_revision(self):
        import copy
        from app.legacy_publication_validation import opportunity_current
        from app.catalog_projection import catalog_items
        self.prepare_case()
        self.publish()
        item=self.repo.public_records()[0]
        with self.repo.connection() as db:
            original=json.loads(db.execute('SELECT payload FROM opportunities WHERE id=?',(item['id'],)).fetchone()[0])
            self.assertTrue(opportunity_current(db,item['id'],expected=original,revision=item['revision']))
            db.execute('INSERT INTO catalog_records VALUES (?,?,?,?)',(item['id'],1,json.dumps(item),0))
            changed=copy.deepcopy(original)
            changed['title']='New independently processed publication title'
            db.execute('UPDATE opportunities SET payload=? WHERE id=?',(json.dumps(changed),item['id']))
            db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                (item['id'],json.dumps(changed),'confirmed','2026-11-13T12:00:00Z'))
        with self.repo.connection() as db:
            self.assertFalse(opportunity_current(db,item['id'],expected=original))
            self.assertFalse(opportunity_current(db,item['id'],revision=item['revision']))
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):self.assertEqual(catalog_items(self.repo),[])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class PublicationCommitPostgresTest(PublicationCommitTest):
    repository=contracts.IngestionPostgresTest.repository

    def test_projection_rechecks_decisions_at_its_commit(self):
        from contextlib import contextmanager
        from app.catalog_projection import project_catalog
        self.prepare_case()
        with patch.dict(os.environ,{'DENTRO_INCREMENTAL_CATALOG':'1'}):
            self.publish()
            job=self.queue.claim(['catalog_project'])
            self.assertIsNotNone(job)
            connect=self.repo.connection
            seen=[]
            reads=[]
            test=self
            class BoundaryConnection:
                def __init__(self,db):self.db=db
                def __getattr__(self,name):return getattr(self.db,name)
                def execute(self,query,params=()):
                    if query == 'SELECT payload FROM opportunities WHERE id=?':reads.append(True)
                    if query == 'SELECT payload FROM opportunities WHERE id=?' and len(reads)==2:
                        with test.owner_repo.connection() as mutation:
                            decision=retain_decision(mutation,test.ids[1][0],test.policy,
                                [{'role':'projection-race','ordinal':0,'kind':'candidate','id':test.ids[1][0]}],
                                'rejected','projection race',{})
                            mutation.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1',
                                (decision,test.digest))
                        seen.append(True)
                    return self.db.execute(query,params)
            @contextmanager
            def boundary():
                with connect() as db:yield BoundaryConnection(db)
            with patch.object(self.repo,'connection',boundary):project_catalog(self.repo,job)
        self.assertEqual(seen,[True])
        with self.repo.connection() as db:self.assertIsNone(db.execute('SELECT payload FROM catalog_records').fetchone()[0])



def race_test(mode,boundary):
    def check(self):self.run_case(mode,boundary)
    return check


for mode in ('baseline','reject','rotate','replace','revoke','grant','lease'):
    for boundary in ('_persist_source_run','_materialize_source_run'):
        setattr(PublicationCommitPostgresTest,'test_race_'+mode+boundary,race_test(mode,boundary))
