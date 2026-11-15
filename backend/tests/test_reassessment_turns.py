"""Real queue turns retain revision progress and yield fairly without payload scans."""
import json
import os
import unittest
from unittest.mock import patch
from app.document_facts import publish_document_facts
from app.job_queue import Acknowledged
from app.document_reassessment_turn import current_reference
import test_ingestion_contracts as contracts


class ReassessmentTurnsTest(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository

    def seed(self,total=221,unrelated=1000):
        with self.repo.connection() as db:
            run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                ('source','partial','2026-11-01','{}')).lastrowid
            for i in range(total+unrelated):
                digest='b'*64 if i<unrelated else 'a'*64
                document={'url':f'https://publisher.example.org/{i}.pdf','sha256':digest,'archive_key':'source/'+digest}
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                    (run,json.dumps({'url':f'https://publisher.example.org/{i}','title':'Official fixture','documents':[document]})))
            self.key='source/'+'a'*64
            db.execute('INSERT INTO document_fact_requests VALUES (?,?,?,NULL,?,?)',(self.key,'classify','1'*64,1,0))
        from app.ingestion_routes import set_route
        for route in ('shared-resources','source:source'):
            set_route(self.repo,route,'legacy',1,{'reason':'legacy reassessment fixture'})
        self.queue.enqueue('document_classification','classify',{'archive_key':self.key})

    def claim(self):
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE state='queued' AND kind='document_classification'")
        return self.queue.claim(['document_classification'])

    def test_backfill_restart_revision_change_and_bounded_pages(self):
        self.seed()
        first=publish_document_facts(self.repo,self.claim())
        self.assertIsInstance(first,Acknowledged)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT completed_revision FROM document_fact_requests').fetchone()[0])
        cursors=[]
        changed=False
        for turn in range(30):
            job=self.claim()
            result=publish_document_facts(self.repo,job)
            state=self.queue.get('classify')['payload'].get('reassessment',{})
            if state.get('cursor'):
                cursors.append(state['cursor']['after_id'])
                if not changed:
                    with self.repo.connection() as db:db.execute('UPDATE document_fact_requests SET requested_revision=?',('2'*64,))
                    changed=True
            if not isinstance(result,Acknowledged):
                self.queue.finish(job)
                break
        else:self.fail('Bounded fixture failed to finish in 30 turns')
        self.assertTrue(changed)
        self.assertGreaterEqual(len(cursors),3)
        with self.repo.connection() as db:
            row=db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests').fetchone()
        self.assertEqual((row[0],row[1]),('2'*64,'2'*64))

    def test_continuation_yields_to_other_document_and_preserves_dead_work(self):
        self.seed(total=1,unrelated=0)
        self.queue.enqueue('document_classification','second',{'archive_key':'source/'+'b'*64})
        self.queue.enqueue('document_classification','exhausted',{'archive_key':'source/'+'c'*64})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key='exhausted'")
        job=self.claim()
        from app.document_reassessment_turn import continue_reassessment
        continue_reassessment(self.repo,job,'1'*64,{'upper':1,'after_id':0,'after_url':''},'yield')
        other=self.queue.claim(['document_classification'])
        self.assertNotEqual(other['id'],job['id'])
        self.assertEqual(self.queue.get('exhausted')['state'],'dead')

    def test_repaired_history_resumes_without_resetting_work(self):
        self.seed(total=1,unrelated=0)
        with self.repo.connection() as db:
            run=db.execute('SELECT id FROM source_runs').fetchone()[0]
            bad=db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                (run,json.dumps({'url':'https://publisher.example.org/bad','documents':[{}]}))).fetchone()[0]
        self.assertIsInstance(publish_document_facts(self.repo,self.claim()),Acknowledged)
        self.assertEqual(self.queue.get('classify')['payload']['reference_backfill_generation'],1)
        with self.repo.connection() as db:
            db.execute('UPDATE source_observations SET payload=? WHERE rowid=?',
                (json.dumps({'url':'https://publisher.example.org/bad','documents':[]}),bad))
        job=self.claim()
        result=publish_document_facts(self.repo,job)
        self.assertNotIsInstance(result,Acknowledged)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT completed_revision FROM document_fact_requests').fetchone()[0],'1'*64)

    def test_crash_after_persistence_replays_without_duplicate_run(self):
        from unittest.mock import patch
        from app.document_reference_backfill import backfill_references
        self.seed(total=1,unrelated=0)
        backfill_references(self.repo,'reassessment-v1-0')
        original=self.repo.record_source_run
        def interrupted(*args,**kwargs):
            original(*args,**kwargs)
            raise RuntimeError('crash after persistence')
        job=self.claim()
        with patch.object(self.repo,'record_source_run',side_effect=interrupted),self.assertRaisesRegex(RuntimeError,'crash after persistence'):
            publish_document_facts(self.repo,job)
        self.queue.finish(job,'simulated worker crash')
        retry=self.claim()
        publish_document_facts(self.repo,retry)
        with self.repo.connection() as db:
            rows=db.execute('SELECT result FROM source_runs').fetchall()
        self.assertEqual(sum(json.loads(row[0]).get('collection_mode')=='reclassification' for row in rows),1)

    def test_latest_evidence_uses_real_dates_without_merging_publication_contexts(self):
        self.seed(total=1,unrelated=0)
        with self.repo.connection() as db:
            db.execute("UPDATE source_runs SET checked_at='2026-11-01T10:00:00+03:00'")
            run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                ('source','partial','2026-11-01T09:00:00Z','{}')).lastrowid
            document={'url':'https://publisher.example.org/0.pdf','sha256':'b'*64}
            for publication in ('https://publisher.example.org/0','https://publisher.example.org/independent'):
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                    (run,json.dumps({'title':'Official fixture','url':publication,'documents':[document]})))
            references=[dict(row) for row in db.execute('SELECT * FROM source_document_references ORDER BY observation_id')]
        self.assertIsNone(current_reference(self.repo,references[0]))
        self.assertIsNotNone(current_reference(self.repo,references[1]))
        self.assertIsNotNone(current_reference(self.repo,references[2]))

    def test_expired_worker_cannot_replace_continuation_state(self):
        from app.document_reassessment_turn import continue_reassessment
        from app.job_queue import LeaseLost
        self.seed(total=1,unrelated=0)
        old=self.claim()
        with self.repo.connection() as db:db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(old['id'],))
        replacement=self.claim()
        self.assertNotEqual(old['lease_token'],replacement['lease_token'])
        with self.assertRaises(LeaseLost):
            continue_reassessment(self.repo,old,'1'*64,None,'stale attempt')
        self.assertNotIn('reassessment',self.queue.get('classify')['payload'])

    def test_another_archive_cannot_borrow_the_job_lease(self):
        from app.extraction_jobs import reassess_archive
        self.seed(total=1,unrelated=0)
        with self.assertRaisesRegex(ValueError,'does not match its leased job'):
            reassess_archive(self.repo,'source/'+'b'*64,self.claim())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0],0)

    def test_worker_acknowledges_deferred_history_without_finishing_the_job(self):
        import tempfile
        from app.worker import process_job
        self.seed(total=1,unrelated=0)
        with self.repo.connection() as db:
            run=db.execute('SELECT id FROM source_runs').fetchone()[0]
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                (run,json.dumps({'url':'https://publisher.example.org/bad','documents':[{}]})))
        job=self.claim()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '1'}):
            self.assertEqual(process_job(self.repo,self.queue,job,folder+'/catalog.json'),'deferred')
        state=self.queue.get('classify')
        self.assertEqual((state['state'],state['attempts'],state['lease_token']),('queued',0,None))

    def test_history_completion_recaptures_references_arriving_above_old_ceiling(self):
        self.seed(total=101,unrelated=100)
        self.assertIsInstance(publish_document_facts(self.repo,self.claim()),Acknowledged)
        with self.repo.connection() as db:
            original=db.execute('SELECT MIN(id) FROM source_runs').fetchone()[0]
            late=db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                (original,json.dumps({'url':'https://publisher.example.org/late','title':'Official fixture',
                 'documents':[{'url':'https://publisher.example.org/late.pdf','sha256':'a'*64,'archive_key':self.key}]}))).fetchone()[0]
        for _ in range(15):
            job=self.claim();result=publish_document_facts(self.repo,job)
            if not isinstance(result,Acknowledged):break
        else:self.fail('Late reference did not complete in bounded fixture turns')
        with self.repo.connection() as db:
            results=[json.loads(row[0]) for row in db.execute('SELECT result FROM source_runs')]
        self.assertIn(late,[row.get('reclassified_observation_id') for row in results])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ReassessmentTurnsPostgresTest(ReassessmentTurnsTest):
    repository=contracts.IngestionPostgresTest.repository
