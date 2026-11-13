"""Exercise historical reference maintenance on real isolated legacy metadata stores."""
from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

from app.document_reference_backfill import BackfillInputChanged, backfill_references
from app.document_reference_schema import SCHEMA, SQLITE, POSTGRES
from app.ingestion_supervisor import ExecutionRepository
from app.publication_storage import MAX_RECORD_BYTES


BASE = '''
CREATE TABLE source_runs(id BIGINT PRIMARY KEY,source_id TEXT NOT NULL);
CREATE TABLE source_document_versions(source_id TEXT,url TEXT,sha256 TEXT,run_id BIGINT,PRIMARY KEY(source_id,url));
CREATE TABLE ingestion_schema_versions(version INTEGER PRIMARY KEY,description TEXT NOT NULL);
CREATE TABLE ingestion_migrations(id TEXT PRIMARY KEY,cursor TEXT NOT NULL,counts TEXT NOT NULL,created_at BIGINT,updated_at BIGINT);
CREATE TABLE ingestion_migration_items(migration_id TEXT REFERENCES ingestion_migrations(id),item_key TEXT,outcome TEXT,payload TEXT,
 PRIMARY KEY(migration_id,item_key));
INSERT INTO source_runs VALUES (1,'first'),(2,'second');
INSERT INTO source_document_versions VALUES ('first','https://publisher.example.org/file.pdf','newer',1);
'''


class ReferenceBackfillTest(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'development.sqlite3'
        self.repo=ExecutionRepository({'sqlite_path':str(self.path)})
        with sqlite3.connect(self.path) as db:
            db.executescript(BASE+'CREATE TABLE source_observations(run_id BIGINT NOT NULL,payload TEXT NOT NULL);')

    def document(self,digest='a'*64,url='https://publisher.example.org/file.pdf'):
        return {'sha256':digest,'url':url}

    def seed(self,records):
        with self.repo.connection() as db:
            for observation,source,payload in records:
                raw=json.dumps(payload) if not isinstance(payload,str) else payload
                db.execute('INSERT INTO source_observations(rowid,run_id,payload) VALUES (?,?,?)',(observation,source,raw))
            if hasattr(db,'raw'):
                db.execute(SCHEMA);db.execute(POSTGRES)
            else:
                db.executescript(SCHEMA+SQLITE)

    def rows(self,table):
        with self.repo.connection() as db:return [dict(r) for r in db.execute('SELECT * FROM '+table)]

    def test_multiple_batches_restart_gaps_duplicates_and_fixed_ceiling(self):
        ids=list(range(1,102))+list(range(200,351))
        payload={'documents':[self.document(),self.document(),self.document('b'*64,'https://publisher.example.org/other.pdf')]}
        self.seed([(i,1 if i%2 else 2,payload) for i in ids])
        with patch('collectors.sources.fetch',side_effect=AssertionError('Maintenance downloaded a file')), \
             patch('app.pdf_text.extract_pdf',side_effect=AssertionError('Maintenance extracted a PDF')):
            first=backfill_references(self.repo,'history')
            self.assertEqual((first['processed'],first['cursor'],first['upper_bound']),(100,100,350))
            self.repo=ExecutionRepository(self.repo.locator)
            with self.repo.connection() as db:
                db.execute('INSERT INTO source_observations(rowid,run_id,payload) VALUES (351,1,?)',(json.dumps(payload),))
            self.assertEqual(len(self.rows('source_document_references')),202)
            second=backfill_references(self.repo,'history')
            third=backfill_references(self.repo,'history')
            repeated=backfill_references(self.repo,'history')
        self.assertEqual([first['processed'],second['processed'],third['processed'],repeated['processed']],[100,100,52,0])
        self.assertEqual((third['examined'],third['referenced'],third['references'],third['unresolved']),(252,252,504,0))
        self.assertTrue(third['all_migrated'])
        self.assertEqual(third['upper_bound'],350)
        refs=self.rows('source_document_references')
        self.assertEqual(len(refs),506)
        self.assertEqual({r['observation_id'] for r in refs},set(ids+[351]))
        self.assertEqual(self.rows('source_document_versions')[0]['sha256'],'newer')

    def test_malformed_partial_and_empty_records_do_not_block_later_rows(self):
        valid=self.document()
        self.seed([(1,1,'broken json'),(2,1,[]),(3,1,{'documents':None}),
            (4,1,{'documents':[valid,{},7]}),(5,1,{}),(6,2,{'documents':[valid]})])
        result=backfill_references(self.repo,'bad-records')
        self.assertTrue(result['complete']);self.assertFalse(result['all_migrated'])
        self.assertEqual((result['examined'],result['referenced'],result['references'],result['unresolved'],result['empty']),(6,2,2,4,1))
        items=self.rows('ingestion_migration_items')
        self.assertEqual(len(items),6)
        self.assertEqual({r['outcome'] for r in items},{'unresolved','empty','referenced'})
        receipt=json.loads(next(r['payload'] for r in items if r['item_key']=='4'))
        self.assertEqual(receipt['invalid_documents'],2)
        self.assertIn('metadata_sha256',receipt)
        self.assertNotIn('documents',receipt)

    def test_oversized_record_is_not_loaded_and_aggregate_byte_budget_yields(self):
        large={'padding':'x'*(MAX_RECORD_BYTES//2+100),'documents':[self.document()]}
        self.seed([(1,1,'x'*(MAX_RECORD_BYTES+1)),(2,1,large),(3,1,large),(4,1,{})])
        first=backfill_references(self.repo,'bytes')
        self.assertEqual((first['processed'],first['cursor'],first['unresolved']),(2,2,1))
        receipt=json.loads(self.rows('ingestion_migration_items')[0]['payload'])
        self.assertEqual(receipt['issues'],['metadata_read_limit_exceeded'])
        self.assertNotIn('metadata_sha256',receipt)
        final=backfill_references(self.repo,'bytes')
        self.assertTrue(final['complete']);self.assertFalse(final['all_migrated'])
        self.assertEqual(final['examined'],4)

    def test_reference_budget_keeps_partial_progress_explicitly_unresolved(self):
        documents=[self.document(url=f'https://publisher.example.org/{i}.pdf') for i in range(101)]
        self.seed([(1,1,{'documents':documents}),(2,1,{'documents':[self.document()]})])
        result=backfill_references(self.repo,'many-files')
        self.assertEqual((result['examined'],result['references'],result['unresolved']),(2,101,1))
        self.assertFalse(result['all_migrated'])
        self.assertIn('reference_pair_limit_exceeded',self.rows('ingestion_migration_items')[0]['payload'])

    def test_failure_before_checkpoint_commit_rolls_back_references_and_receipts(self):
        self.seed([(1,1,{'documents':[self.document()]}),(2,1,{'documents':[self.document()]})])
        with self.repo.connection() as db:
            db.execute('CREATE TABLE checkpoint_failure_gate(enabled INTEGER)')
            db.execute('INSERT INTO checkpoint_failure_gate VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("CREATE FUNCTION reject_checkpoint() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF (SELECT enabled FROM checkpoint_failure_gate)=1 THEN RAISE EXCEPTION 'checkpoint failure'; END IF; RETURN NEW; END $$")
                db.execute('CREATE TRIGGER reject_checkpoint BEFORE UPDATE ON ingestion_migrations FOR EACH ROW EXECUTE FUNCTION reject_checkpoint()')
            else:
                db.execute("CREATE TRIGGER reject_checkpoint BEFORE UPDATE ON ingestion_migrations WHEN (SELECT enabled FROM checkpoint_failure_gate)=1 BEGIN SELECT RAISE(ABORT,'checkpoint failure'); END")
        with self.assertRaisesRegex(Exception,'checkpoint failure'):backfill_references(self.repo,'atomic')
        self.assertEqual(self.rows('source_document_references'),[])
        self.assertEqual(self.rows('ingestion_migration_items'),[])
        checkpoint=self.rows('ingestion_migrations')[0]
        self.assertEqual(checkpoint['cursor'],'0')
        self.assertEqual(json.loads(checkpoint['counts'])['examined'],0)
        with self.repo.connection() as db:
            db.execute('UPDATE checkpoint_failure_gate SET enabled=0')
        retried=backfill_references(self.repo,'atomic')
        self.assertEqual((retried['examined'],retried['references']),(2,2))

    def test_invalid_limits_do_not_create_checkpoint(self):
        self.seed([])
        for limit in (0,101,True):
            with self.subTest(limit=limit),self.assertRaises(ValueError):
                backfill_references(self.repo,'limits',limit)
        self.assertEqual(self.rows('ingestion_migrations'),[])

    def test_imported_nonpositive_ids_are_not_silently_skipped(self):
        self.seed([(i,1,{'documents':[self.document()]}) for i in (-5,0,1)])
        first=backfill_references(self.repo,'imported',1)
        self.assertEqual(first['cursor'],-5)
        backfill_references(self.repo,'imported',1)
        final=backfill_references(self.repo,'imported',1)
        self.assertTrue(final['all_migrated'])
        self.assertEqual(final['examined'],3)
        self.assertEqual({row['observation_id'] for row in self.rows('source_document_references')},{-5,0,1})

    def test_other_migration_checkpoints_and_receipts_are_preserved(self):
        self.seed([(1,1,{'documents':[self.document()]})])
        with self.repo.connection() as db:
            db.execute("INSERT INTO ingestion_migrations VALUES ('other','opaque-cursor','{}',1,1)")
            db.execute("INSERT INTO ingestion_migration_items VALUES ('other','old','retained','{}')")
        result=backfill_references(self.repo,'history')
        self.assertTrue(result['all_migrated'])
        other=next(row for row in self.rows('ingestion_migrations') if row['id']=='other')
        self.assertEqual((other['cursor'],other['counts'],other['updated_at']),('opaque-cursor','{}',1))
        self.assertEqual(next(row for row in self.rows('ingestion_migration_items') if row['migration_id']=='other')['outcome'],'retained')

    def test_a_foreign_checkpoint_kind_cannot_be_reused(self):
        self.seed([(1,1,{})])
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?)',
                ('document-references:collision','0',json.dumps({'kind':'other','upper_bound':1}),1,1))
        before=self.rows('ingestion_migrations')
        with self.assertRaisesRegex(ValueError,'not an observation reference backfill'):
            backfill_references(self.repo,'collision')
        self.assertEqual(self.rows('ingestion_migrations'),before)

    def test_mutation_between_prepare_and_commit_cannot_authorize_stale_reference(self):
        self.seed([(1,1,{'documents':[self.document()]})])
        original=self.repo.connection
        calls=0
        @contextmanager
        def changing_connection():
            nonlocal calls
            calls+=1
            if calls==4:
                with original() as db:
                    db.execute('UPDATE source_observations SET payload=? WHERE rowid=1',
                        (json.dumps({'documents':[self.document('b'*64)]}),))
            with original() as db:yield db
        proxy=copy.copy(self.repo);proxy.connection=changing_connection
        with self.assertRaises(BackfillInputChanged):backfill_references(proxy,'changing')
        self.assertEqual(self.rows('ingestion_migration_items'),[])
        self.assertEqual(self.rows('ingestion_migrations')[0]['cursor'],'0')
        self.assertEqual({r['digest'] for r in self.rows('source_document_references')},{'b'*64})
        result=backfill_references(self.repo,'changing')
        self.assertTrue(result['all_migrated'])

    def test_concurrent_turns_cannot_double_count_or_skip_rows(self):
        from concurrent.futures import ThreadPoolExecutor
        self.seed([(i,1,{'documents':[self.document()]}) for i in range(1,151)])
        def turn():
            try:
                return backfill_references(self.repo,'concurrent')
            except BackfillInputChanged:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:turn(),range(2)))
        self.assertTrue(any(result is not None for result in results))
        final=backfill_references(self.repo,'concurrent')
        self.assertEqual((final['examined'],final['references']),(150,150))
        self.assertTrue(final['all_migrated'])
        self.assertEqual(len(self.rows('ingestion_migration_items')),150)

    def test_command_runs_one_turn_without_schema_startup_or_full_history_loop(self):
        import subprocess
        import sys
        self.seed([(1,1,{'documents':[self.document()]}),(2,1,{'documents':[self.document()]})])
        environment={**os.environ}
        if 'database_url' in self.repo.locator:
            environment['DENTRO_DATABASE_URL']=self.repo.locator['database_url']
        else:
            environment.pop('DENTRO_DATABASE_URL',None)
            environment['DENTRO_DATA_DIR']=str(self.path.parent)
        command=[sys.executable,'-m','app.document_reference_backfill','--run-id','command','--batch-size','1']
        first=subprocess.run(command,env=environment,capture_output=True,text=True,timeout=15)
        self.assertEqual(first.returncode,0,first.stderr)
        result=json.loads(first.stdout)
        self.assertEqual((result['processed'],result['cursor'],result['upper_bound']),(1,1,2))
        self.assertFalse(result['complete'])
        second=subprocess.run(command,env=environment,capture_output=True,text=True,timeout=15)
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertTrue(json.loads(second.stdout)['all_migrated'])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ReferenceBackfillPostgresTest(ReferenceBackfillTest):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        schema='p04_'+uuid.uuid4().hex
        base=os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base,autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.repo=ExecutionRepository({'database_url':make_conninfo(base,options='-csearch_path='+schema)})
        with self.repo.connection() as db:
            db.execute(BASE)
            db.execute('CREATE TABLE source_observations(id BIGINT PRIMARY KEY,run_id BIGINT NOT NULL,payload TEXT NOT NULL)')

    def test_unindexable_legacy_url_is_unresolved_and_does_not_block_next_observation(self):
        import hashlib
        suffix=''.join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(100))
        self.seed([(1,1,{'documents':[self.document(),self.document(url='https://publisher.example.org/zzz/'+suffix)]}),
                   (2,1,{'documents':[self.document()]})])
        result=backfill_references(self.repo,'storage-limit')
        self.assertTrue(result['complete']);self.assertFalse(result['all_migrated'])
        self.assertEqual((result['examined'],result['unresolved'],result['references']),(2,1,1))
        self.assertEqual({row['observation_id'] for row in self.rows('source_document_references')},{2})
        receipt=json.loads(next(row['payload'] for row in self.rows('ingestion_migration_items') if row['item_key']=='1'))
        self.assertEqual(receipt['sqlstate'],'54000')
        self.assertIn('reference_storage_limit',receipt['issues'])

    def test_legacy_jsonb_incompatible_data_does_not_block_next_observation(self):
        self.seed([(1,1,{'excerpt':'legacy\x00text','documents':[self.document()]}),
                   (2,1,{'documents':[self.document()]})])
        result=backfill_references(self.repo,'data-error')
        self.assertEqual((result['examined'],result['unresolved'],result['references']),(2,1,1))
        self.assertTrue(result['complete']);self.assertFalse(result['all_migrated'])
        receipt=json.loads(next(row['payload'] for row in self.rows('ingestion_migration_items') if row['item_key']=='1'))
        self.assertEqual(receipt['sqlstate'],'22P05')
        self.assertIn('reference_data_error',receipt['issues'])
