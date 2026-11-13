"""Rehearse CPU escalation through immutable candidates and the restricted validator."""
import hashlib
import json
from pathlib import Path
import secrets
import sys

from app.ingestion_routes import capture_routes,set_route
from app.ingestion_storage import identity
from app.job_queue import JobQueue,LeaseLost
from app.page_validation_jobs import enqueue_validation
from app.page_validation_policy import runtime_policy_fields
from app.page_validation_store import retain_candidate,retain_policy
from app.page_validation_worker import run_page_validation
from app.pdf_text import ExtractionError


def extract_cpu_candidate(path,page,stage):
    """Bound the existing CPU layout/OCR engines to one page and 120 seconds."""
    from app.ingestion_pdf import run_page_process
    if not isinstance(path,str) or type(page) is not int or page<1 or stage not in ('layout','ocr'):
        raise ValueError('Invalid V12 CPU extraction request')
    result=run_page_process([sys.executable,'-m','tools.v12_pdf_cpu',path,stage,str(page)],120)
    if result['timed_out'] or len(result['pages'])!=1 or result['pages'][0]['page']!=page:
        raise ExtractionError('V12 CPU stage did not finish its physical page')
    return {key:value for key,value in result['pages'][0].items() if key not in ('validation','independent_verification')}


class PdfWorkflow:
    """Keep the exact canary, decisions and pending retry across bounded reruns."""
    def __init__(self,repo,validator_url,output,document,page,legacy,native):
        from app.postgres import PostgresRepository
        if (not isinstance(document,dict) or not isinstance(native,dict) or not isinstance(legacy,dict)
                or type(page) is not int or native.get('page')!=page or not isinstance(native.get('text'),str)):
            raise ValueError('Invalid V12 PDF workflow evidence')
        self.repo,self.document,self.page=repo,document,page
        self.worker=object.__new__(PostgresRepository);self.worker.database_url=validator_url
        self.path=Path(output)/'pdf-workflow.json'
        fields=runtime_policy_fields()
        expected={'document':document,'page':page,'native_text_sha256':hashlib.sha256(native['text'].encode()).hexdigest(),
            'runtime':list(fields)}
        if self.path.exists():
            self.state=json.loads(self.path.read_text())
            if self.state['inputs']!=expected:raise ValueError('V12 PDF checkpoint evidence or validation policy changed')
            with repo.connection() as db:
                current=capture_routes(db,['shared-resources','source:'+self.state['source']],'v2')
            if current!=self.state['fence']:raise ValueError('V12 PDF checkpoint routes changed')
        else:
            self.state={'inputs':expected,'source':'v12-quality-'+secrets.token_hex(4),'attempts':[]}
            self._prepare(fields,native,legacy)
            self.save()

    def save(self):
        """Atomically retain failure and retry evidence without copying page text into the receipt."""
        pending=self.path.with_suffix('.pending');pending.write_text(json.dumps(self.state,indent=2)+'\n');pending.replace(self.path)

    def _prepare(self,fields,native,legacy):
        for route in ('shared-resources','source:'+self.state['source']):
            with self.repo.connection() as db:current=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()
            set_route(self.repo,route,'v2',0 if current is None else current[0],{'reason':'isolated V12 quality canary'})
        with self.repo.connection() as db:
            db.execute("INSERT INTO discovery_records VALUES (?,'retained',1,'publication','{}','pending','{}',NULL,0)",(self.state['source'],))
            self.state['policy_id']=retain_policy(db,*fields)
            self.state['fence']=capture_routes(db,['shared-resources','source:'+self.state['source']],'v2')
        self.state['native_id']=self.candidate('native',native,'native')
        self.state['legacy_id']=self.candidate('native',legacy,'legacy')

    def candidate(self,stage,payload,label):
        """Retain raw CPU output; cached acceptance flags never become trusted evidence."""
        clean={key:value for key,value in payload.items() if key not in ('validation','independent_verification')}
        with self.repo.connection() as db:
            return retain_candidate(db,self.document['sha256'],self.page,stage,clean,'v12-'+label,
                identity({'stage':stage,'revision':'v12-cpu-fallback-v1'}))

    def _committed(self,request):
        with self.repo.connection() as db:
            row=db.execute('''SELECT r.snapshot,e.decision_id,d.outcome,d.reason,d.candidate_id,d.stage
                FROM page_validation_outbox e JOIN
                (SELECT d.*,c.stage FROM page_validation_decisions d JOIN page_validation_candidates c ON c.id=d.candidate_id) d
                ON d.id=e.decision_id JOIN page_validation_requests r ON r.id=e.request_id
                WHERE e.request_id=? AND e.generation=r.generation ORDER BY e.generation DESC LIMIT 1''',(request,)).fetchone()
            if row is None:return None
            result=dict(row)
            # Outbox generation versions a request; selection advances the pinned page generation.
            result['generation']=json.loads(result.pop('snapshot'))['input']['selection_generation']+1
            result['publication_revision']=db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        return result

    def validate(self,name,candidate):
        """Submit one stage once, preserving queued dependency waits and committed history."""
        attempt=next((item for item in self.state['attempts'] if item['name']==name),None)
        if attempt is None:
            with self.repo.connection() as db:
                selection=db.execute('SELECT generation FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',
                    (self.document['sha256'],self.page,self.state['policy_id'])).fetchone()
            snapshot={'selection_generation':0 if selection is None else selection[0],'native_candidate_id':self.state['native_id'],
                'document':self.document,'record_key':'retained','record_revision':1}
            request=enqueue_validation(self.repo,candidate,self.state['policy_id'],snapshot,self.state['fence'],self.state['source'])
            attempt={'name':name,'candidate_id':candidate,'request_id':request};self.state['attempts'].append(attempt);self.save()
        if attempt['candidate_id']!=candidate:raise ValueError('V12 candidate changed during retry')
        committed=self._committed(attempt['request_id'])
        if committed is not None:
            if 'result' in attempt:committed['publication_revision']=attempt['result']['publication_revision']
            attempt['result']=committed;self.save();return committed
        queue=JobQueue(self.worker)
        # Verification must not steal another retained validation job from the copied queue.
        with self.repo.connection() as db:
            foreign=db.execute("SELECT 1 FROM worker_jobs WHERE kind='ingestion_validation' AND state IN ('queued','running') AND job_key<>? LIMIT 1",
                ('page-validation:'+attempt['request_id'],)).fetchone()
        if foreign is not None:raise ValueError('Other validation work must remain isolated from the V12 canary')
        job=queue.claim(['ingestion_validation'],lease_seconds=180)
        if job is None:
            attempt['waiting']='not_claimable';self.save()
            raise ValueError('V12 validation has no claimable job; request and retry state preserved')
        try:
            result=run_page_validation(self.worker,job)
        except Exception as error:
            current=queue.get(job['job_key'])
            if current['state']=='running' and current['lease_token']==job['lease_token']:
                try:queue.finish(job,'V12 worker failure: '+type(error).__name__)
                except LeaseLost:pass
            attempt.setdefault('failures',[]).append({'type':type(error).__name__});self.save();raise
        if result.outcome!='succeeded':
            attempt['waiting']=result.outcome;self.save()
            raise ValueError('V12 validation awaits dependency: '+result.outcome)
        committed=self._committed(attempt['request_id'])
        if committed is None:raise ValueError('V12 worker acknowledged without an immutable decision')
        attempt['result']=committed;attempt.pop('waiting',None);self.save()
        return committed

    def recover(self,path,native):
        """Try native, layout and OCR in order, stopping only at a trusted accepted decision."""
        self.validate('legacy',self.state['legacy_id'])
        result=self.validate('native',self.state['native_id'])
        chosen=self.state['native_id'];payload=native
        if result['outcome']=='accepted':return chosen,payload,result
        stages=('layout','ocr')
        for index,stage in enumerate(stages):
            previous=next((item for item in self.state['attempts'] if item['name']==stage and 'candidate_id' in item),None)
            if previous is None and any(item['name'] in stages[index+1:] and 'candidate_id' in item
                    and ('result' not in item or item['result']['outcome']=='accepted') for item in self.state['attempts']):
                continue
            if previous is not None:
                from app.page_validation_store import _decode_decimals
                with self.repo.connection() as db:row=db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(previous['candidate_id'],)).fetchone()
                payload=_decode_decimals(json.loads(row['payload']));chosen=previous['candidate_id']
            else:
                try:payload=extract_cpu_candidate(path,self.page,stage)
                except (ExtractionError,OSError) as error:
                    self.state.setdefault('extraction_failures',[]).append({'stage':stage,'type':type(error).__name__,'message':str(error)[:300]})
                    self.save();continue
                chosen=self.candidate(stage,payload,stage)
            result=self.validate(stage,chosen)
            if result['outcome']=='accepted':return chosen,payload,result
        self.state['resolution']='cpu_fallbacks_exhausted';self.save()
        raise ValueError('V12 CPU fallbacks exhausted; rejected evidence retained and model processing not invoked')

    def run(self,path,native):
        """Prove accepted/rejected/restored decisions without assuming native extraction succeeds."""
        from app.page_validation_readers import required_policy
        self.state['resolution']='in_progress';self.save()
        chosen,payload,accepted=self.recover(path,native)
        mismatch=self.candidate(accepted['stage'],{**payload,'text':'V12 controlled mismatch'},'mismatch')
        rejected=self.validate('mismatch',mismatch)
        restored=self.validate('restored',chosen)
        if rejected['outcome']=='accepted' or restored['outcome']!='accepted':raise ValueError('Expected refused mismatch and restored accepted evidence')
        if restored['generation']<=rejected['generation'] or restored['publication_revision']<=rejected['publication_revision']:
            raise ValueError('Rollback rewound a revision')
        with self.repo.connection() as db:
            if required_policy(db,self.document['sha256'])!=self.state['policy_id']:
                raise ValueError('V12 document requires a different validation policy')
            current=db.execute('SELECT generation,decision_id FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',
                (self.document['sha256'],self.page,self.state['policy_id'])).fetchone()
        if current is None or (current['generation'],current['decision_id'])!=(restored['generation'],restored['decision_id']):
            raise ValueError('V12 selection advanced after the recorded rollback')
        self.state['resolution']='verified';self.save()
        return {'document_sha256':self.document['sha256'],'page':self.page,'policy_id':self.state['policy_id'],
            'worker_outcomes':[item['result'] for item in self.state['attempts'] if 'result' in item],
            'accepted_stage':accepted['stage'],'immutable_history_preserved':True}
