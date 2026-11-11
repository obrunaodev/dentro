"""Replay pinned official captures through normal source, queue and validation APIs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date,datetime,timezone
from unittest.mock import patch

from app.bootstrap_registry import import_registry
from app.bootstrap_discovery import initialize_discovery
from app.source_registry import SourceRegistry
from app.source_review import decide_source
from app.source_validation import validate_candidate
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction,identity
from app.job_queue import JobQueue
from collectors.registry import validate_source

ROOT=Path(__file__).resolve().parents[1]
DOCS=ROOT.parent/'docs'/'verification'


class OfficialQualificationReplay:
    def __init__(self,repo,directory,captures,cache):
        self.repo,self.directory,self.captures,self.cache=repo,Path(directory),Path(captures),cache
        self.registry,self.queue=SourceRegistry(repo),JobQueue(repo)
        self.manifest=json.loads((DOCS/'page-validation-v10-b-source-manifest.json').read_text())
        self.receipt={'status':'running','coverage_complete':False,'source_cutover_allowed':False,'steps':[]}
        self.deadline=time.monotonic()+900

    def step(self,name,**result):
        if time.monotonic()>self.deadline:raise TimeoutError('Qualification replay exceeded 15-minute execution budget')
        self.receipt['steps'].append({'step':name,**result})
        print(json.dumps({'step':name,**result}),flush=True)
        if os.environ.get('DENTRO_B5_RECEIPT'):
            Path(os.environ['DENTRO_B5_RECEIPT']).write_text(json.dumps(self.receipt,ensure_ascii=False,indent=2))

    def verify_captures(self):
        for key in ('institution','root','calendar'):
            item=self.manifest['captures'][key]
            body=(self.captures/item['file']).read_bytes()
            assert hashlib.sha256(body).hexdigest()==item['sha256']
        item=self.manifest['edition']
        self.pdf=(self.captures/'edition.pdf').read_bytes()
        assert len(self.pdf)==item['bytes'] and hashlib.sha256(self.pdf).hexdigest()==item['sha256']
        for item in self.manifest['authority_excerpts']:
            body=(self.captures/self.manifest['captures'][item['capture']]['file']).read_bytes()
            assert body[item['offset']:item['offset']+item['bytes']]==item['literal'].encode()
        self.step('pinned_authority_and_pdf',digest=self.manifest['edition']['sha256'])

    def bootstrap(self):
        seed=self.directory/'seed';seed.mkdir()
        original=json.loads((ROOT/'reference_data'/'official_sources.json').read_text())
        state=self.manifest['candidate_source']['geography']['state']
        minimal={'schema_version':1,'sources':[],'states':[s for s in original['states'] if s['sigla']==state],
                 'municipalities':[],'summary':{},'provenance':[]}
        (seed/'official_sources.json').write_text(json.dumps(minimal))
        for name in ('it_research.json','research_manifest.json','coverage_policy.json'):
            shutil.copyfile(ROOT/'reference_data'/name,seed/name)
        import_registry(self.repo,seed)
        initialize_discovery(self.repo,ROOT/'reference_data'/'discovery_policy.json')
        self.actor={'id':self.repo.create_user('b5-local-reviewer','isolated-review-test','admin'),'username':'b5-local-reviewer'}
        for name in ('page-validation-v10-b2-reader.json','page-validation-v10-b3-reader.json','page-validation-v10-b4-reader.json'):
            recipe=json.loads((DOCS/name).read_text())
            assert hashlib.sha256((DOCS/recipe['prior_recipe']).read_bytes()).hexdigest()==recipe['prior_recipe_sha256']
        source=json.loads(json.dumps(self.manifest['candidate_source']))
        source['config']=json.loads((DOCS/'page-validation-v10-b2-reader.json').read_text())['config']
        source['config']['act_boundary']=json.loads((DOCS/'page-validation-v10-b4-reader.json').read_text())['act_boundary']
        source['enabled']=True
        artifact=json.loads((DOCS/'page-validation-v10-b5-reader.json').read_text())
        assert source==artifact['source'],'Combined B5 recipe differs from replay configuration'
        self.definition=validate_source(source)
        self.source=self.definition['id']
        self.entry={'id':self.source,'label':source['label'],'url':source['url'],'jurisdiction':source['jurisdiction'],
            'branch':source['branch'],'kind':'gazette','geography':self.definition['geography'],
            'provenance_url':self.manifest['captures']['institution']['url'],'reader_template':self.definition}
        assert self.registry.discover(self.entry)
        set_route(self.repo,'shared-resources','v2',0,{'reason':'isolated official replay'})
        set_route(self.repo,'source:'+self.source,'v2',0,{'reason':'isolated official replay'})
        self.approve(self.source,self.entry['label'])
        institution={**self.entry,'id':'institution:'+identity({'url':self.manifest['captures']['institution']['url']}),
            'kind':'institution','url':self.manifest['captures']['institution']['url'],
            'label':self.manifest['ownership_evidence']['opening']['issuer_literal']}
        institution.pop('reader_template')
        assert self.registry.discover(institution)
        self.approve(institution['id'],institution['label'])
        self.step('authority_review_api',source=self.source)

    def approve(self,key,name):
        entry=self.registry.get(key)
        decision={'action':'approve','note':'Pinned official institution link and journal declaration verified against original hashes.',
            'institution':name,'identity_confirmed':True,'evidence_url':self.manifest['captures']['institution']['url'],
            'jurisdiction':entry['jurisdiction'],'branch':entry['branch'],'state':entry['geography']['state'],'municipality_id':None}
        return decide_source(self.repo,key,entry['revision'],decision,self.actor)

    def calendar(self,url,**kwargs):
        assert url==self.manifest['captures']['calendar']['url'],url
        body=json.loads(kwargs['data'])
        assert {key:int(value) for key,value in body.items()}==self.manifest['captures']['calendar']['request_body'],body
        return (self.captures/self.manifest['captures']['calendar']['file']).read_bytes()

    def qualify_and_list(self):
        chosen=date.fromisoformat(self.manifest['edition']['date'])
        class CapturedDate(date):
            @classmethod
            def today(cls):return chosen
        class CapturedDatetime(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(chosen.year,chosen.month,chosen.day,12,tzinfo=timezone.utc)
        self.queue.enqueue('source_validation','b5:qualification',{'source_id':self.source})
        with patch('collectors.sources.date',CapturedDate),patch('collectors.sources.fetch',side_effect=self.calendar):
            job=self.queue.claim(['source_validation'],lease_seconds=180)
            result=validate_candidate(self.repo,self.source,job)
            self.queue.finish(job)
        entry=self.registry.get(self.source)
        assert result['status']=='sample_validated',entry.get('protocol_validation')
        assert entry['reader']['state']=='enumeration_ready',entry['reader']
        from app.ingestion_listing import request_listing,enumerate_listing
        definition={**entry['definition'],'registry_id':self.source}
        with patch('app.ingestion_listing.datetime',CapturedDatetime):request_listing(self.repo,self.source,definition)
        with patch('collectors.sources.fetch',side_effect=self.calendar):
            result=enumerate_listing(self.repo,self.queue.claim(['ingestion_listing'],lease_seconds=180))
        with self.repo.connection() as db:
            records=db.execute('SELECT record_key,revision,payload FROM discovery_records WHERE source_id=?',(self.source,)).fetchall()
        self.step('listing_records_retained',result=str(result),records=len(records))
        target=next(row for row in records if json.loads(row['payload'])['url']==self.manifest['edition']['url'])
        self.record_key,self.record_revision=target['record_key'],target['revision']
        self.receipt['reader']={k:entry['reader'][k] for k in ('channel_id','reader_revision','state','fingerprint','receipt')}
        self.step('normal_qualification_and_listing',status=result.outcome,records=len(records),record_key=self.record_key)

    def claim_key(self,key,kind):
        queued=self.queue.get(key)
        assert queued is not None,key
        self.queue.promote(key,queued['payload'])
        for _ in range(32):
            job=self.queue.claim([kind],lease_seconds=180)
            assert job is not None,key
            if job['job_key']==key:return job
            self.queue.defer(job,'Outside the pinned qualification sample',3600)
        raise AssertionError('Qualification sample queue bound exceeded')

    def acquire(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        job=self.claim_key('admission:'+self.source+':'+self.record_key,'ingestion_admission')
        assert admit_candidate(self.repo,job).outcome=='edition_inventoried'
        job=self.queue.claim(['ingestion_fetch'],lease_seconds=180)
        with patch('app.ingestion_downloads.fetch',return_value=self.pdf):result=download_owned_resource(self.repo,job)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize'],lease_seconds=180))
        with self.repo.connection() as db:
            row=db.execute('SELECT * FROM gazette_indexing').fetchone()
            assert row is not None,result
            self.index=dict(row)
            self.edition=json.loads(row['payload'])
        assert self.edition['document']['sha256']==self.manifest['edition']['sha256']
        self.step('normal_acquisition_and_index_request',index_id=self.index['id'],digest=self.edition['document']['sha256'])

    def configure_validator(self):
        import uuid,psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo,conninfo_to_dict
        self.owner_url=self.repo.database_url
        app='app_'+uuid.uuid4().hex;validator='validator_'+uuid.uuid4().hex
        with psycopg.connect(self.owner_url,autocommit=True) as db:
            for login in (app,validator):db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE").format(sql.Identifier(login)))
        subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py','--application-login',app,
            '--validator-login',validator,'--schema',conninfo_to_dict(self.owner_url)['options'].split('=')[1]],
            env={**os.environ,'DATABASE_URL':self.owner_url},capture_output=True,text=True,check=True,timeout=20)
        self.validator_url=make_conninfo(self.owner_url,user=validator,password='fixture')
        self.validator_repo=type(self.repo)(self.validator_url)

    def load_candidates(self):
        from app.ingestion_page_plan import retain_page_batch
        connection=sqlite3.connect('file:'+self.cache+'?mode=ro',uri=True)
        data={}
        for number,stage,raw,check in connection.execute('SELECT page,stage,payload,validation FROM document_page_versions WHERE digest=?',
                                                        (self.edition['document']['sha256'],)):
            content=json.loads(raw)
            literal={k:v for k,v in content.items() if k not in ('validation','independent_verification','url_continuation_proof','cached_url_reverified')}
            data.setdefault(number,[]).append((stage,literal,json.loads(check).get('accepted') is True))
        connection.close()
        assert len(data)==self.manifest['edition']['physical_pages']
        from app.layout_literals import restore_cell_literals
        from app.pdf_signature_text import preserve_signature_text
        from app.document_quality import NUMBER
        from collections import Counter
        for number,values in data.items():
            previous=sorted(values,key=lambda item:(not item[2],('native','ocr','vision','layout').index(item[0])))[0]
            original=next(item[1] for item in values if item[0]=='native')
            prefer_repaired=bool(Counter(NUMBER.findall(original['text']))-Counter(NUMBER.findall(previous[1]['text'])))
            native=next(item[1] for item in values if item[0]=='native')
            for offset,(stage,content,_) in enumerate(values):
                if stage=='layout':
                    repaired=preserve_signature_text(str(self.captures/'edition.pdf'),[restore_cell_literals(content)])[0]
                    complete=not (Counter(NUMBER.findall(native['text']))-Counter(NUMBER.findall(repaired['text'])))
                    values[offset]=(stage,repaired,complete and prefer_repaired)
        # Old checks rank replay attempts only; acceptance always comes from fresh worker decisions.
        self.candidates={number:sorted(values,key=lambda item:(not item[2],('native','layout','ocr','vision').index(item[0]))) for number,values in data.items()}
        with transaction(self.repo) as db:
            for start in range(1,self.manifest['edition']['physical_pages']+1,8):
                pages=[{**next(item[1] for item in data[n] if item[0]=='native'),
                    'validation':{'accepted':False,'reason':'retained_candidate_requires_validation'}} for n in range(start,min(start+8,self.manifest['edition']['physical_pages']+1))]
                retain_page_batch(db,self.edition['document']['sha256'],'native',{'total_pages':self.manifest['edition']['physical_pages'],'pages':pages})
        self.step('untrusted_candidates_loaded',pages=len(data))

    def validate_pages(self, required_pages=None, allow_unresolved=False):
        from app.page_validation_ingress import prepare_cpu_validation,require_cpu_policy
        from app.page_validation_store import retain_candidate,resolve_page
        from app.page_validation_jobs import enqueue_validation
        from app.page_validation_worker import run_page_validation
        runtime=prepare_cpu_validation();digest=self.edition['document']['sha256']
        with transaction(self.repo) as db:self.policy=require_cpu_policy(db,digest,runtime)
        required=set(range(self.manifest['ownership_evidence']['opening']['physical_page'],self.manifest['ownership_evidence']['annex']['reference_page']+1))
        required.update(range(self.manifest['ownership_evidence']['annex']['target_page'],self.manifest['ownership_evidence']['annex']['end_page']+1))
        if required_pages is not None:required=set(required_pages)
        pending=sorted(required)
        for round_number in range(4):
            if not pending:break
            for number in pending:
                stage,content,_=self.candidates[number][round_number]
                native=next(item[1] for item in self.candidates[number] if item[0]=='native')
                with transaction(self.repo) as db:
                    original=retain_candidate(db,digest,number,'native',native,'retained-input-v1',identity({'stage':'native'}))
                    candidate=retain_candidate(db,digest,number,stage,content,'retained-input-v1',identity({'stage':stage}))
                    selected=resolve_page(db,digest,number,self.policy)
                snapshot={'selection_generation':0 if selected['state']=='missing' else selected['selection_generation'],
                    'native_candidate_id':original,'document':self.edition['document'],'record_key':self.record_key,'record_revision':self.record_revision}
                enqueue_validation(self.repo,candidate,self.policy,snapshot,self.edition['_ingestion_fence'],self.source)
            from concurrent.futures import ThreadPoolExecutor
            def run_next(_):
                for attempt in range(3):
                    job=JobQueue(self.validator_repo).claim(['ingestion_validation'],lease_seconds=180)
                    if job is None:
                        time.sleep(1)
                        continue
                    result=run_page_validation(self.validator_repo,job)
                    if result.outcome=='deferred':
                        time.sleep(1)
                        continue
                    assert result.outcome=='succeeded',result
                    return result
                raise AssertionError('Validator scheduling retry bound exceeded')
            with ThreadPoolExecutor(max_workers=2) as workers:
                for offset,_ in enumerate(workers.map(run_next,range(len(pending)))):
                    if offset%8==7:self.step('validation_progress',round=round_number,done=offset+1,total=len(pending))
            with self.repo.connection() as db:
                rejected=[number for number in pending if resolve_page(db,digest,number,self.policy)['state']!='accepted']
            self.step('validation_round',round=round_number,rejected=rejected)
            with self.repo.connection() as db:
                unresolved=[number for number in self.candidates if resolve_page(db,digest,number,self.policy)['state']!='accepted']
            self.receipt['validation']={'accepted':len(self.candidates)-len(unresolved),'unresolved_pages':unresolved,'required_unit_pages':sorted(required)}
            if not required.intersection(unresolved):
                pending=[]
                break
            pending=[number for number in rejected if number in required and len(self.candidates[number])>round_number+1]
            if not pending:
                if allow_unresolved:
                    self.step('explicit_unresolved_pages',pages=sorted(required.intersection(unresolved)))
                    return
                raise AssertionError('Required unit candidates exhausted: '+str(sorted(required.intersection(unresolved))))
        assert not pending,pending
        self.step('trusted_unit_validation_complete',accepted=self.receipt['validation']['accepted'],required_accepted=len(required),unresolved_pages=self.receipt['validation']['unresolved_pages'],policy_id=self.policy)

    def index_and_admit(self):
        from app.ingestion_gazette_cpu import index_edition_cpu
        from app.ingestion_candidate_jobs import admit_candidate
        for _ in range((self.manifest['edition']['physical_pages']+7)//8):
            job=self.queue.claim(['ingestion_gazette'],lease_seconds=180)
            assert job is not None
            result=index_edition_cpu(self.repo,job)
        with self.repo.connection() as db:
            row=db.execute('SELECT * FROM gazette_indexing WHERE id=?',(self.index['id'],)).fetchone()
            self.acts=[json.loads(r[0]) for r in db.execute('SELECT payload FROM gazette_index_acts WHERE index_id=?',(self.index['id'],))]
            notice=self.manifest['ownership_evidence']['opening']['notice_number']+'/'+self.manifest['edition']['date'][:4]
            self.parent=next(a for a in self.acts if a['native_id']==notice and not a.get('is_annex'))
            self.annex=next(a for a in self.acts if a.get('is_annex') and a['start']['page']==self.manifest['ownership_evidence']['annex']['target_page'])
            assert self.parent['boundary_confirmed'] and self.annex['boundary_confirmed']
            key=identity({'resource':row['resource_key'],'unit':self.parent['unit_key']})
        job=self.claim_key('admission:'+self.source+':'+key,'ingestion_admission')
        result=admit_candidate(self.repo,job)
        assert result.outcome=='admitted',result
        self.step('indexed_and_admitted',index_state=row['state'],parent=[self.parent['start']['page'],self.parent['end']['page']],
                  annex=[self.annex['start']['page'],self.annex['end']['page']])

    def reconcile_and_read(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_units import isolated_act_pages
        from app.ingestion_facts import extract_page_facts
        for _ in range(16):
            job=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
            if job is None:break
            assert reconcile_pdf(self.repo,job).outcome in ('succeeded','checkpointed')
        with self.repo.connection() as db:
            associations=db.execute('SELECT * FROM contest_resources WHERE resource_key=?',(self.index['resource_key'],)).fetchall()
            assert len(associations)==2,len(associations)
            assert len({row['workspace_id'] for row in associations})==1
            provenance=[]
            for row in associations:
                assert row['applied_generation']==row['desired_generation']
                owned=[]
                unit=json.loads(row['desired_input'])['context']['unit_locator']
                for first in range(unit['start']['page'],unit['end']['page']+1,8):
                    owned+=isolated_act_pages(db,row['id'],row['applied_generation'],self.edition['document']['sha256'],first,8)
                expected=list(range(unit['start']['page'],unit['end']['page']+1))
                assert [page['page'] for page in owned]==expected
                if unit['unit_key']==self.parent['unit_key']:
                    assert 'Secretaria-Geral da Presidência' not in owned[-1]['text']
                provenance.append({'association_id':row['id'],'workspace_id':row['workspace_id'],'unit':unit,
                                   'pages_read':len(owned),'generation':row['applied_generation']})
        for _ in range(16):
            job=self.queue.claim(['ingestion_facts'],lease_seconds=180)
            if job is None:break
            result=extract_page_facts(self.repo,job)
            assert result.outcome in ('succeeded','checkpointed','complete','facts_continued','facts_complete'),result
        with self.repo.connection() as db:
            fact_pages=db.execute('SELECT association_id,COUNT(*) AS pages FROM ingestion_page_facts GROUP BY association_id').fetchall()
            assert sum(row['pages'] for row in fact_pages)==sum(item['pages_read'] for item in provenance)
        self.receipt['units']=provenance
        self.step('owned_units_reconciled_and_consultable',units=len(provenance),facts=sum(row['pages'] for row in fact_pages))

    def run(self):
        self.verify_captures();self.bootstrap();self.qualify_and_list();self.acquire()
        self.configure_validator();self.load_candidates();self.validate_pages();self.index_and_admit();self.reconcile_and_read()
        entry=self.registry.get(self.source)
        entry['verified_sample']={'document_sha256':self.edition['document']['sha256'],'policy_id':self.policy,
            'units':self.receipt['units'],'coverage_complete':False,'production_activated':False}
        self.registry.revise(entry,entry['revision'],'official_sample_workflow_verification')
        self.receipt['verified_source_revision']=self.registry.get(self.source)['revision']
        self.receipt['status']='qualified_sample'
        self.step('sample_qualification_complete')
        return self.receipt
