"""P01 diagnostic: two-connection races at real repository write boundaries.

This intentionally exits 1 while stale publication remains reproducible.
It is outside normal regression discovery; P02 must turn failures into regressions.
Requires an isolated PostgreSQL database and the existing prepared CPU image.
Synthetic accepted candidates exercise commit consistency, not OCR accuracy.
"""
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
from app.page_validation_store import retain_policy,retain_candidate,retain_decision
from app.ingestion_routes import set_route,capture_routes
from app.page_validation_jobs import enqueue_validation,commit_validation
from app.job_queue import LeaseLost
from test_ingestion_gazette import edition_pdf
from test_ingestion_validated_pages import select_pages
from test_legacy_validation_readers import LegacyReadersTest
import test_ingestion_contracts as contracts

TEXT=['Instituto de Pesquisa, torna publico o concurso.',
'EDITAL 01/2026 DE ABERTURA DO CONCURSO PUBLICO. Regime estatutario.',
'Cargo: Analista de Tecnologia da Informacao. Vagas: 2.',
'Local de trabalho: AA. Inscricoes no periodo de 05/11/2026 a 20/11/2026.']

class Probe(LegacyReadersTest):
    repository=contracts.IngestionPostgresTest.repository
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
        self.queue.enqueue('document_classification','writer',{'archive_key':'fixture/'+self.digest})
        self.writer_job=self.queue.claim(['document_classification'])
        self.doc={**stored_document(self.repo,self.digest),'url':'https://publisher.example.org/journal/edital.pdf',
            'sha256':self.digest,'archive_key':'fixture/'+self.digest,'kind':'edital','media_type':'application/pdf'}
        self.observation={'url':'https://publisher.example.org/journal/contest-test','title':'Concurso publico',
            'institution':'Instituto de Pesquisa','source_definition':self.entry['definition'],'documents':[self.doc]}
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
        print(json.dumps({'mode':mode,'boundary':boundary,'before':before,'after':after,'error':error,'pids':pids},default=str),flush=True)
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

if __name__=='__main__':
    import sys,traceback,contextlib
    results=[]
    for mode in ('baseline','reject','rotate','replace','revoke','grant','lease'):
        for boundary in ('_persist_source_run','_materialize_source_run'):
            case=Probe('runTest')
            error=None
            with open('/proof/verified-'+mode+'-'+boundary+'.log','w') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
                try:
                    case.setUp()
                    case.run_case(mode,boundary)
                except Exception as exc:
                    error=type(exc).__name__+': '+str(exc)
                    traceback.print_exc()
                finally:case.doCleanups()
            results.append({'mode':mode,'boundary':boundary,'passed':error is None,'error':None if error is None else error[:160]})
            print(mode,boundary,'PASS' if error is None else 'FAIL',flush=True)
    with open('/proof/verified-results.json','w') as f:json.dump(results,f,indent=2)
    print('DIAGNOSTIC: %d checks, %d passed, %d failed'%(len(results),sum(x['passed'] for x in results),sum(not x['passed'] for x in results)),flush=True)
    sys.exit(1 if any(not x['passed'] for x in results) else 0)
