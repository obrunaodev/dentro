"""Qualify versioned credentials on a disposable database cloned from the fenced candidate."""
from concurrent.futures import ThreadPoolExecutor
import time
import asyncio
import hashlib
import json
import os
from datetime import date
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from psycopg.conninfo import make_conninfo

from app.domain import Opportunity
from app.job_queue import JobQueue, LeaseLost
from app.observation_content import storage_policy, StorageCodecError
from app.observation_storage import (StorageContention, load_observation, prepare_storage,
    recheck_observation, restore_inline_observation, store_observation)
from app.page_validation_store import retain_candidate, retain_decision, retain_policy
from app.postgres import PostgresRepository


@unittest.skipUnless(os.environ.get('ST14_RACE_CLONE'), 'requires disposable candidate clone')
class CandidateRaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database = os.environ['ST14_RACE_CLONE']
        if not database.startswith('st14_race_'):
            raise ValueError('Use a disposable race clone')
        for kind in ('runtime', 'migration', 'maintenance', 'validator'):
            user = 'dentro_candidate_' + kind + '_v1'
            options = '-c statement_timeout=5000 -c lock_timeout=1000'
            if kind == 'maintenance':
                options += ' -c role=dentro_candidate_owner_v1'
            dsn = make_conninfo(dbname=database, host='127.0.0.1', user=user, options=options,
                                password=(Path('/run/secrets') / user).read_text().strip())
            setattr(cls, kind, PostgresRepository(dsn))
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        env = patch.dict(os.environ, DATABASE_URL=cls.runtime.database_url, DENTRO_DATA_DIR=cls.folder.name,
                         DENTRO_AGENT_ENABLED='1')
        env.start()
        cls.addClassCleanup(env.stop)
        with cls.maintenance.connection() as db:
            policy, descriptor = storage_policy()
            db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(?,?) ON CONFLICT DO NOTHING',
                       (policy,json.dumps(descriptor,sort_keys=True,separators=(',',':'))))
            db.execute("UPDATE observation_storage_control SET write_policy_id=?,mode='mixed',revision=revision+1",(policy,))

    def setUp(self):
        self.source = uuid.uuid4().hex
        self.url = 'https://publisher.example.org/contest/' + self.source
        with self.runtime.connection() as db:
            self.run_id = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                (self.source,'partial','2026-11-15T00:00:00Z','{}')).lastrowid
            db.execute("""INSERT INTO registry_sources(id,jurisdiction,branch,url,payload,authority_status,updated_at)
                VALUES(?,'state','executive',?,?,'approved','2026-11-15')""",
                (self.source,self.url,json.dumps({'id':self.source,'url':self.url,'definition':None})))

    def mode(self, value):
        with self.maintenance.connection() as db:
            db.execute('UPDATE observation_storage_control SET mode=?,revision=revision+1',(value,))

    def evidence(self, label, shared_text=None):
        digest = hashlib.sha256((self.source+label).encode()).hexdigest()
        text = (digest+' official text ')*68 if shared_text is None else shared_text
        with self.runtime.connection() as db:
            policy = retain_policy(db,'candidate-race','b'*64,'selected-page-contract')
            candidate = retain_candidate(db,digest,1,'native',{'page':1,'text':text},'fixture','c'*64)
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(digest,policy))
        with self.validator.connection() as db:
            decision = retain_decision(db,candidate,policy,[{'role':'native','ordinal':0,'kind':'candidate','id':candidate}],
                                       'accepted','candidate fixture',{})
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,1,?,?)',(digest,1,policy,candidate,decision))
        document = {'url':self.url+'/'+label+'.pdf','sha256':digest,'archive_key':'original/'+digest,
                    'status':'extracted','media_type':'application/pdf','pages':[{'page':1,'text':text,'accepted':True,
                    'validation':{'policy_id':policy,'candidate_id':candidate,'decision_id':decision,'selection_generation':1}}]}
        raw = prepare_storage(json.dumps({'title':label,'url':self.url+'/'+label,'documents':[document],
              'source_definition':{'url':self.url,'role':'institution','allowed_hosts':['publisher.example.org'],
                                   'path_prefix':'/contest','config':{}}}))
        with self.runtime.connection() as db:
            db.execute('BEGIN')
            identity = store_observation(db,raw,self.run_id).observation_id
        with self.runtime.connection() as db:
            token = load_observation(db,identity,self.source).token
        item = Opportunity('case-'+str(identity),'Official concurso','Institution','state','published','confirmed_it',
                           'MG','statutory','concurso',document['url'],observation_id=identity,verification='automatic_evidence')
        return raw,item,token

    def publish(self, item, token, **kwargs):
        return self.runtime.put_reviewed_opportunity(item,automatic=True,observation_token=token,**kwargs)

    def test_shared_root_rollback_and_retry(self):
        raw = prepare_storage(json.dumps({'act_text':self.source*180}))
        for abort in (True,False):
            with self.runtime.connection() as first:
                first.execute('BEGIN')
                store_observation(first,raw,self.run_id)
                with self.assertRaises(StorageContention), self.runtime.connection() as second:
                    second.execute('BEGIN')
                    store_observation(second,raw,self.run_id)
                if abort:
                    first.raw.rollback()
            with self.runtime.connection() as db:
                count = db.execute('SELECT count(*) FROM observation_snapshots WHERE snapshot_id=?',(raw.content.snapshot_id,)).fetchone()[0]
                self.assertEqual(count,int(not abort))
        with self.runtime.connection() as db:
            db.execute('BEGIN')
            store_observation(db,raw,self.run_id)
            self.assertEqual(db.execute('SELECT count(*) FROM source_observations WHERE payload_snapshot_id=?',
                                       (raw.content.snapshot_id,)).fetchone()[0],2)

    def test_migration_and_assessment_then_reverse(self):
        self.mode('rollback_compatible')
        self.addCleanup(self.mode,'mixed')
        raw,item,token = self.evidence('convert')
        self.mode('mixed')
        with self.runtime.connection() as reader:
            reader.execute('BEGIN')
            recheck_observation(reader,token)
            with self.assertRaises(StorageContention), self.migration.connection() as writer:
                writer.execute('BEGIN')
                store_observation(writer,raw,self.run_id,token)
        with self.migration.connection() as writer:
            writer.execute('BEGIN')
            store_observation(writer,raw,self.run_id,token)
            with self.assertRaises(StorageContention):
                self.publish(item,token)
        with self.assertRaisesRegex(StorageCodecError,'storage_changed'):
            self.publish(item,token)
        with self.runtime.connection() as db:
            fresh = load_observation(db,item.observation_id,self.source).token
        self.assertTrue(self.publish(item,fresh))
        self.mode('rollback_compatible')
        with self.migration.connection() as db:
            db.execute("INSERT INTO observation_storage_pins(snapshot_id,owner_kind,owner_id) VALUES(?,'migration',?)",
                       (raw.content.snapshot_id,self.source))
        with self.migration.connection() as db:
            db.execute('BEGIN')
            restore_inline_observation(db,raw,fresh,self.source)
            with self.assertRaises(StorageContention):
                self.publish(item,fresh)
        with self.assertRaisesRegex(StorageCodecError,'storage_changed'):
            self.publish(item,fresh)

    def await_blocked_session(self, barrier, future):
        deadline = time.monotonic()+4
        while not barrier.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted
            AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
            if future.done():
                future.result()
                self.fail('Worker finished before reaching the database barrier')
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.01)

    def test_publication_loses_lease_source_or_validation_authority(self):
        for change in ('lease','validation','source'):
            with self.subTest(change=change):
                raw,item,token = self.evidence(change)
                queue = JobQueue(self.runtime)
                key = self.source+change
                queue.enqueue('fixture_'+change,key,{})
                job = queue.claim(['fixture_'+change])
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with self.runtime.connection() as barrier:
                        barrier.execute('BEGIN IMMEDIATE')
                        future = pool.submit(self.publish,item,token,job_lease=job)
                        self.await_blocked_session(barrier,future)
                        if change=='validation':
                            doc=json.loads(raw.original_text)['documents'][0]
                            proof=doc['pages'][0]['validation']
                            with self.validator.connection() as db:
                                decision=retain_decision(db,proof['candidate_id'],proof['policy_id'],
                                    [{'role':'review','ordinal':0,'kind':'candidate','id':proof['candidate_id']}],
                                    'rejected','withdrawn during publication',{})
                                db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=?',
                                           (decision,doc['sha256']))
                        else:
                            with self.runtime.connection() as db:
                                if change=='lease':
                                    db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(job['id'],))
                                else:
                                    db.execute("UPDATE registry_sources SET authority_status='rejected',revision=revision+1 WHERE id=?",(self.source,))
                    if change=='lease':
                        with self.assertRaises(LeaseLost):
                            future.result(timeout=8)
                    else:
                        self.assertFalse(future.result(timeout=8))
                with self.runtime.connection() as db:
                    self.assertIsNone(db.execute('SELECT id FROM opportunities WHERE id=?',(item.id,)).fetchone())
                if change!='lease':
                    queue.finish(job)

    def test_arriving_request_stays_pending(self):
        from app.document_facts import publish_document_facts
        key = self.source + '/' + '9'*64
        queue = JobQueue(self.runtime)
        queue.enqueue('document_classification', self.source, {'archive_key':key})
        job = queue.claim(['document_classification'])
        with self.runtime.connection() as db:
            db.execute("INSERT INTO document_fact_requests(archive_key,job_key,requested_revision,assessment_version,updated_at) VALUES(?,?,?,1,0)",
                       (key,self.source,'a'*64))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.maintenance.connection() as barrier:
                barrier.execute('LOCK TABLE source_document_references IN ACCESS EXCLUSIVE MODE')
                future = pool.submit(publish_document_facts,self.runtime,job)
                self.await_blocked_session(barrier,future)
                with self.runtime.connection() as producer:
                    producer.execute('UPDATE document_fact_requests SET requested_revision=? WHERE archive_key=?',('b'*64,key))
            future.result(timeout=8)
        with self.runtime.connection() as db:
            revisions = db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests WHERE archive_key=?',(key,)).fetchone()
            self.assertEqual(tuple(revisions.values()),('b'*64,'a'*64))
        self.assertEqual(queue.get(self.source)['state'],'queued')

    def test_identical_text_keeps_opposite_decisions_independent(self):
        from app import main
        from asgi_request import request
        text = ('Shared official wording ' + self.source) * 100
        first, second = [self.evidence(label, text) for label in ('first','second')]
        user = self.runtime.create_user(self.source,'fixture-password','admin')
        login = self.runtime.login(self.source,'fixture-password')
        for _, item, token in (first,second):
            self.assertTrue(self.publish(item,token))
            self.runtime.save(user,item.id)
        rows = [json.loads(raw.original_text)['documents'][0] for raw,_,_ in (first,second)]
        accepted, rejected = [doc['pages'][0]['validation'] for doc in rows]
        self.assertNotEqual(accepted['candidate_id'],rejected['candidate_id'])
        self.assertNotEqual(rows[0]['sha256'],rows[1]['sha256'])
        with self.runtime.connection() as db:
            roots = [entry[0].content.snapshot_id for entry in (first,second)]
            blobs = db.execute('SELECT snapshot_id,blob_sha256 FROM observation_snapshot_strings WHERE snapshot_id IN (?,?)',roots).fetchall()
            self.assertEqual(len(blobs),2)
            self.assertEqual(len({row['blob_sha256'] for row in blobs}),1)
        with self.validator.connection() as db:
            new_decision = retain_decision(db,rejected['candidate_id'],rejected['policy_id'],
                [{'role':'review','ordinal':0,'kind':'candidate','id':rejected['candidate_id']}],
                'rejected','reviewed second document independently',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=?',
                       (new_decision,rows[1]['sha256']))
        status, catalog, _ = asyncio.run(request(main.app,'GET','/api/catalog',login,None,b'view=followed'))
        self.assertEqual(status,200)
        ids = {row['id'] for row in catalog['items']}
        self.assertIn(first[1].id,ids)
        self.assertNotIn(second[1].id,ids)
        with patch.object(main,'answer_question',return_value={'answer':'fixture','citations':[]}) as model:
            for _, item, _ in (second,first):
                result = asyncio.run(request(main.app,'POST','/api/chat',login,
                    {'question':'Conteúdo?', 'opportunity_id':item.id}))
                if item == second[1]:
                    self.assertEqual(result[0],404)
                    model.assert_not_called()
                else:
                    self.assertEqual(result[0],200)
                    pages = [page for doc in model.call_args.args[1] for page in doc.get('pages',[])]
                    self.assertTrue(any(page['text']==text for page in pages))
                    self.assertNotIn(rows[1]['url'],str(model.call_args))

    def test_corruption_withholds_catalog_and_chat(self):
        from app import main
        from asgi_request import request
        uid = self.runtime.create_user(self.source,'fixture-password','admin')
        login = self.runtime.login(self.source,'fixture-password')
        def call(path,body=None,query=b''):
            return asyncio.run(request(main.app,'POST' if body else 'GET',path,login,body,query))
        healthy = None
        for damage in ('healthy','blob','manifest'):
            raw,item,token = self.evidence(damage)
            self.assertTrue(self.publish(item,token))
            self.runtime.save(uid,item.id)
            snapshot = Path(self.folder.name)/'catalog.json'
            # Keep cached entries discoverable independently of current preferences and dates.
            public = [{**record,'status':'authorized','catalog_age':{'publication_date':date.today().isoformat()}}
                      for record in self.runtime.public_records()]
            snapshot.write_text(json.dumps({'items':public,'last_published_at':'2026-11-15T00:00:00Z'}))
            with patch.object(main,'SNAPSHOT_PATH',str(snapshot)), patch.object(main,'answer_question',
                 return_value={'answer':'validated','citations':[]}) as model:
                question = {'question':'Conteúdo?','opportunity_id':item.id}
                self.assertEqual(call('/api/chat',question)[0],200)
                self.assertTrue(model.called)
                before = call('/api/catalog',query=b'view=followed')
                self.assertIn(item.id,[row['id'] for row in before[1]['items']])
                anonymous = asyncio.run(request(main.app,'GET','/api/catalog','',None))
                self.assertIn(item.id,[row['id'] for row in anonymous[1]['items']])
                if damage=='healthy':
                    healthy=item
                    continue
                with self.maintenance.connection() as db:
                    # Fault injection affects only the synthetic clone; restore its immutable trigger in the same transaction.
                    if damage=='blob':
                        db.execute('ALTER TABLE observation_text_blobs DISABLE TRIGGER observation_content_immutable')
                        db.execute("UPDATE observation_text_blobs SET literal=overlay(literal placing '!' from 2 for 1) WHERE blob_sha256=?",
                                   (raw.content.blobs[0].blob_sha256,))
                        db.execute('ALTER TABLE observation_text_blobs ENABLE TRIGGER observation_content_immutable')
                    else:
                        db.execute('ALTER TABLE observation_snapshot_strings DISABLE TRIGGER observation_content_immutable')
                        db.execute('DELETE FROM observation_snapshot_strings WHERE snapshot_id=?',(raw.content.snapshot_id,))
                        db.execute('ALTER TABLE observation_snapshot_strings ENABLE TRIGGER observation_content_immutable')
                model.reset_mock()
                status,body,_ = call('/api/catalog',query=b'view=followed')
                self.assertEqual(status,200)
                self.assertIn(healthy.id,[row['id'] for row in body['items']])
                self.assertNotIn(item.id,[row['id'] for row in body['items']])
                public_status,public_body,_ = asyncio.run(request(main.app,'GET','/api/catalog','',None))
                self.assertEqual(public_status,200)
                public_ids = [row['id'] for row in public_body['items']]
                self.assertIn(healthy.id,public_ids)
                self.assertNotIn(item.id,public_ids)
                self.assertEqual(self.runtime.opportunity_observations(item.id),[])
                self.assertEqual(call('/api/chat',question)[0],404)
                model.assert_not_called()
                self.assertEqual(call('/api/chat',{'question':'Conteúdo?','opportunity_id':healthy.id})[0],200)
