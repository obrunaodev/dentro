"""Exercise current intent claims against real PostgreSQL, CPU rendering, and a local gateway."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from uuid import uuid4

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import LeaseLost,StaleWork
from rebuild.core.encoding import digest
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.pixel_vision import PixelVisionProvider,PROMPT
from rebuild.native.test_pixel_vision import Handler,PINS
from rebuild.repair.scan import recover
from rebuild.repair.test_scan_runtime import REPO,native_run
from rebuild.repair.test_vision_runtime import literal
from rebuild.repair.verification_store import advance_policy
from rebuild.repair.vision_dispatch import retry,work
from rebuild.repair.vision_gateway import GuardedPixelVisionProvider
from rebuild.repair.vision_store import assess_gap,request_pixel


class Gateway(Handler):
    def do_POST(self):
        self.server.calls.append(self.path)
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/dentro/admission':
            self._admit(body)
        elif self.path=='/dentro/chat':
            self._chat(body)
        else:
            self.respond(b'{}',status=404)

    def _admit(self,body):
        gateway=self.server
        gateway.admissions.append(body)
        gateway.admission_seen.set()
        if gateway.admission_gate is not None:
            gateway.admission_gate.wait(20)
        decision=gateway.admission
        if decision=='http_503':
            return self.respond(b'{"error":"busy"}',status=503)
        binding=body['binding']
        reply={'version':1,'binding':binding,'decision':decision,'started':False}
        if decision=='foreign_page':
            reply.update(decision='busy',binding={**binding,'page':True})
        if reply['decision'] in ('busy','held'):
            reply['retry_after_seconds']=30
        else:
            secret=uuid4().hex
            with gateway.permit_lock:
                gateway.permits[secret]=binding
            reply.update(permit=secret,expires_in_seconds=30)
        self.respond(json.dumps(reply).encode())

    def _chat(self,body):
        gateway=self.server
        with gateway.permit_lock:
            binding=gateway.permits.pop(self.headers.get('X-Dentro-Permit'),None)
        images=[base64.b64decode(image,validate=True) for image in body['messages'][0]['images']]
        if (binding is None or self.headers.get('X-Dentro-Request-Id')!=binding['request_id']
                or list(map(digest,images))!=[binding['target_render_sha256'],binding['context_render_sha256']]):
            return self.respond(b'{}',status=403)
        gateway.chats.append((binding,body))
        gateway.chat_seen.set()
        if gateway.chat_gate is not None:
            gateway.chat_gate.wait(20)
        mode=gateway.chat
        model=PINS['model']['name']
        if mode=='http_503':
            return self.respond(b'{"error":"busy"}',status=503)
        if mode=='disconnect':
            self.close_connection=True
            return
        if mode=='refused':
            return self.respond(json.dumps({'model':model,'outcome':'refused'}).encode())
        literal=None if mode=='unreadable' else gateway.transcript
        response={'model':model,'done':True,'done_reason':'stop','eval_count':8,'message':{
            'role':'assistant','content':json.dumps({'transcript':literal},ensure_ascii=False)}}
        raw=json.dumps(response,ensure_ascii=False).encode()
        gateway.responses.append(raw)
        self.respond(raw)


@contextmanager
def gateway(admission='admitted',chat='valid'):
    server=ThreadingHTTPServer(('127.0.0.1',0),Gateway)
    server.daemon_threads=True
    server.mode,server.calls,server.responses='valid',[],[]
    server.admission,server.chat,server.transcript=admission,chat,'18ª Turma'
    server.admissions,server.chats,server.permits=[],[],{}
    server.permit_lock=threading.Lock()
    server.admission_gate=server.chat_gate=None
    server.admission_seen,server.chat_seen=threading.Event(),threading.Event()
    thread=threading.Thread(target=lambda:server.serve_forever(poll_interval=.01),daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}',server
    finally:
        for gate in (server.admission_gate,server.chat_gate):
            if gate is not None:
                gate.set()
        server.shutdown()
        server.server_close()
        thread.join(2)


class VisionDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client=connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.raw=(REPO/'tests/fixtures/collectors/scanned_official_act.pdf').read_bytes()+b'\n% d4-b '+uuid4().hex.encode()+b'\n'
        cls.source,cls.run_id,_=native_run(cls.connection,cls.client,cls.raw)
        cls.ocr=recover(cls.connection,cls.client,cls.run_id,1)['candidate_id']

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def intent(self,url,order,run_id=None):
        selected=run_id if run_id is not None else self.run_id
        assessment=assess_gap(self.connection,selected,1,literal(self.ocr,order,order+1))
        return request_pixel(self.connection,assessment['assessment_id'],provider=GuardedPixelVisionProvider(url,PINS,admitted=True))

    def local_worker(self,url,intent):
        with connect() as connection:
            return work(connection,self.client,intent['intent_id'],provider=GuardedPixelVisionProvider(url,PINS,admitted=True))

    def ledger(self,intent):
        key=intent['physical_key']
        counters=self.connection.execute('''SELECT state,attempts,lifetime_attempts
            FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s''',(key,)).fetchone()
        attempts=self.connection.execute('''SELECT lifetime_attempt,outcome,candidate_id
            FROM public.dentro_iaia_vision_dispatch_record WHERE physical_key=%s AND lifetime_attempt IS NOT NULL
            ORDER BY lifetime_attempt''',(key,)).fetchall()
        return counters,attempts

    def expire_lease(self,intent):
        self.connection.execute('''UPDATE public.dentro_iaia_native_execution_lease
            SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s''',(intent['physical_key'],))

    @contextmanager
    def cli(self,url,intent,action='work',extra=()):
        with tempfile.TemporaryDirectory(prefix='dentro-d4b-cli-') as folder:
            config=Path(folder)/'provider.json'
            config.write_text(json.dumps({'endpoint':url,'pins':PINS,'admitted':True,'keep_alive_seconds':60,'deadline_seconds':90}))
            config.chmod(0o600)
            command=[sys.executable,'-m','rebuild.repair.verification_cli',action,'--intent',intent['intent_id'],
                     '--provider-config',str(config),*extra]
            process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=5)

    def cli_result(self,url,intent,action='work',extra=()):
        with self.cli(url,intent,action,extra) as process:
            stdout,stderr=process.communicate(timeout=25)
            self.assertEqual(process.returncode,0,stderr)
        return json.loads(stdout)

    def test_a_trusted_busy_wait_survives_worker_restart_and_aliases_dispatch_once(self):
        with gateway(admission='busy') as (url,server):
            intent=self.intent(url,0)
            first=self.cli_result(url,intent)
            self.assertEqual((first['status'],first['admission']['reason']),('waiting','capacity_busy'))
            self.assertTrue(first['admission']['trusted_no_start'])
            self.assertEqual(self.ledger(intent),(('available',0,0),[]))
            _,alias_run,_=native_run(self.connection,self.client,self.raw)
            alias=self.intent(url,0,alias_run)
            self.assertNotEqual(alias['intent_id'],intent['intent_id'])
            self.assertEqual(alias['physical_key'],intent['physical_key'])
            second=self.cli_result(url,alias)
            self.assertEqual(second['retry_at'],first['retry_at'])
            self.assertEqual((len(server.admissions),server.chats),(1,[]))
            self.connection.execute('''UPDATE public.dentro_iaia_vision_dispatch_record SET retry_at=clock_timestamp()-interval '1 second'
                WHERE physical_key=%s AND lifetime_attempt IS NULL''',(intent['physical_key'],))
            server.admission='admitted'
            dispatched=self.cli_result(url,alias)
            replay=self.cli_result(url,intent)
            self.assertEqual((dispatched['outcome'],replay['status'],replay['candidate_id']),('transcribed','cached',dispatched['candidate_id']))
            self.assertEqual((replay['dispatch_token'],replay['dispatch_intent_id']),(dispatched['dispatch_token'],alias['intent_id']))
            self.assertEqual(self.ledger(intent),(('complete',1,1),[(1,'transcribed',dispatched['candidate_id'])]))
            self.assertEqual((len(server.admissions),len(server.chats)),(2,1))
            self.assertFalse(dispatched['fact_approval'])
            self.assert_candidate(dispatched,server)

    def assert_candidate(self,dispatched,server):
        artifact=self.connection.execute('SELECT candidate FROM public.dentro_iaia_pixel_verification_candidate WHERE candidate_id=%s',
            (dispatched['candidate_id'],)).fetchone()[0]
        binding,body=server.chats[0]
        sent=body['messages'][0]
        self.assertEqual(set(sent),{'role','content','images'})
        self.assertEqual(sent['content'],PROMPT)
        self.assertEqual(len(sent['images']),2)
        self.assertEqual(artifact['document_sha256'],digest(self.raw))
        self.assertEqual(artifact['target']['render_sha256'],digest(base64.b64decode(sent['images'][0],validate=True)))
        self.assertEqual(artifact['context']['render_sha256'],binding['context_render_sha256'])
        self.assertEqual(artifact['raw_response'].encode(),server.responses[0])
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_pixel_span_decision WHERE verification_candidate_id=%s',
            (dispatched['candidate_id'],)).fetchone())

    def test_b_generic_preflight_failure_and_foreign_binding_cannot_claim_trusted_wait(self):
        for order,mode in enumerate(('http_503','foreign_page'),1):
            with self.subTest(mode=mode),gateway(admission=mode) as (url,server):
                intent=self.intent(url,order)
                result=self.local_worker(url,intent)
                self.assertEqual((result['status'],result['admission']['trusted_no_start']),('unavailable',False))
                self.assertEqual(self.ledger(intent),(('available',0,0),[]))
                self.assertEqual(server.chats,[])

    def test_c_crash_at_admission_and_after_chat_keeps_correct_attempt_history(self):
        for order,stage in enumerate(('admission','chat'),3):
            with self.subTest(stage=stage),gateway() as (url,server):
                intent=self.intent(url,order)
                gate=threading.Event()
                setattr(server,stage+'_gate',gate)
                with self.cli(url,intent) as process:
                    self.assertTrue(getattr(server,stage+'_seen').wait(20),f'Worker did not reach {stage}')
                    process.kill()
                    process.communicate(timeout=5)
                gate.set()
                spent=int(stage=='chat')
                history=[(1,'unknown',None)] if spent else []
                self.assertEqual(self.ledger(intent),(('leased',spent,spent),history))
                self.expire_lease(intent)
                result=self.cli_result(url,intent)
                self.assertEqual((result['outcome'],result['attempts'],len(server.chats)),('transcribed',spent+1,spent+1))
                self.assertEqual(self.ledger(intent),(('complete',spent+1,spent+1),history+[(spent+1,'transcribed',result['candidate_id'])]))

    def test_d_http_503_disconnect_and_attempt_exhaustion_are_unknown_after_chat(self):
        with gateway(chat='http_503') as (url,server):
            intent=self.intent(url,5)
            for attempt,mode in enumerate(('http_503','disconnect','http_503'),1):
                server.chat=mode
                result=self.local_worker(url,intent)
                self.assertEqual((result['outcome'],result['lifetime_attempts']),('unknown',attempt))
            exhausted=self.local_worker(url,intent)
            self.assertEqual((exhausted['status'],exhausted['outcome']),('exhausted','unknown'))
            self.assertEqual(len(server.chats),3)
            counters,recorded=self.ledger(intent)
            self.assertEqual(counters,('exhausted',3,3))
            self.assertEqual([(row[0],row[1]) for row in recorded],[(1,'unknown'),(2,'unknown'),(3,'unknown')])
            granted=self.cli_result(url,intent,'retry',('--expected-lifetime','3','--reason','Explicit one-crop retry'))
            self.assertEqual((granted['status'],granted['operator_retries']),('retry_granted',1))
            self.assertEqual(len(server.chats),3)
            with self.assertRaises(StaleWork):
                retry(self.connection,intent['intent_id'],provider=GuardedPixelVisionProvider(url,PINS,admitted=True),
                      expected_lifetime=3,reason='Rejected replay of the same grant')
            server.chat='valid'
            resumed=self.local_worker(url,intent)
            self.assertEqual((resumed['attempts'],resumed['lifetime_attempts'],resumed['operator_retries']),(1,4,1))
            self.assertEqual(resumed['outcome'],'transcribed')

    def test_e_explicit_refusal_and_unreadable_pixels_remain_distinct(self):
        for order,mode in enumerate(('refused','unreadable'),6):
            with self.subTest(mode=mode),gateway(chat=mode) as (url,server):
                intent=self.intent(url,order)
                result=self.local_worker(url,intent)
                self.assertEqual((result['outcome'],result['fact_approval']),(mode,False))
                self.assertEqual(self.ledger(intent),(('complete',1,1),[(1,mode,result['candidate_id'])]))
                self.assertEqual(len(server.chats),1)

    def test_f_live_alias_is_busy_and_rotated_token_cannot_publish(self):
        with gateway() as (url,first),gateway() as (alias_url,second),ThreadPoolExecutor(max_workers=1) as pool:
            intent=self.intent(url,8)
            _,alias_run,_=native_run(self.connection,self.client,self.raw)
            alias=self.intent(alias_url,8,alias_run)
            first.transcript='Distinto'
            first.chat_gate=threading.Event()
            pending=pool.submit(self.local_worker,url,intent)
            try:
                self.assertTrue(first.chat_seen.wait(20))
                self.assertEqual(self.local_worker(alias_url,alias)['status'],'busy')
                self.assertEqual(second.admissions,[])
                self.expire_lease(intent)
                received=self.local_worker(alias_url,alias)
            finally:
                first.chat_gate.set()
            with self.assertRaises(LeaseLost):
                pending.result(timeout=20)
            self.assertEqual(received['outcome'],'transcribed')
            self.assertEqual(self.ledger(intent),(('complete',2,2),[(1,'unknown',None),(2,'transcribed',received['candidate_id'])]))

    def test_g_source_withdrawal_during_chat_prevents_publication(self):
        with gateway() as (url,server),ThreadPoolExecutor(max_workers=1) as pool:
            source,run_id,_=native_run(self.connection,self.client,self.raw)
            intent=self.intent(url,9,run_id)
            server.chat_gate=threading.Event()
            pending=pool.submit(self.local_worker,url,intent)
            try:
                self.assertTrue(server.chat_seen.wait(20))
                revoke(self.connection,source,'files',1,'Synthetic D4-B source withdrawal')
            finally:
                server.chat_gate.set()
            with self.assertRaises(StaleWork):
                pending.result(timeout=20)
            self.assertEqual(self.ledger(intent),(('available',1,1),[(1,'unknown',None)]))

    def test_h_wrong_profile_and_direct_adapter_cannot_claim_a_lease(self):
        with gateway() as (url,server):
            intent=self.intent(url,10)
            with self.assertRaises(StaleWork):
                work(self.connection,self.client,intent['intent_id'],provider=GuardedPixelVisionProvider(url,PINS,admitted=True,keep_alive_seconds=61))
            with self.assertRaises(ValueError):
                work(self.connection,self.client,intent['intent_id'],provider=PixelVisionProvider(url,PINS,admitted=True))
            self.assertEqual((self.ledger(intent),server.calls),((None,[]),[]))
            direct=subprocess.run([sys.executable,'-m','rebuild.repair.verification_cli','work',
                                   '--run',self.run_id,'--page','1','--ocr',self.ocr],capture_output=True,text=True,timeout=15)
            self.assertEqual(direct.returncode,2)
            self.assertIn('require --intent and --provider-config',direct.stderr)

    def test_z_policy_change_during_owned_admission_blocks_model_charge(self):
        revision=self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_pixel_verification_policy').fetchone()[0]
        with gateway() as (url,server),ThreadPoolExecutor(max_workers=1) as pool:
            intent=self.intent(url,11)
            server.admission_gate=threading.Event()
            pending=pool.submit(self.local_worker,url,intent)
            try:
                self.assertTrue(server.admission_seen.wait(20))
                advance_policy(self.connection,revision,'Synthetic D4-B revalidation')
            finally:
                server.admission_gate.set()
            with self.assertRaises(StaleWork):
                pending.result(timeout=20)
            self.assertEqual((self.ledger(intent),server.chats),((('available',0,0),[]),[]))


if __name__=='__main__':
    unittest.main()
