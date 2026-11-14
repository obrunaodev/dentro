"""Exact metadata references follow every observation insert without historical backfill."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

import test_ingestion_contracts as contracts


class DocumentReferenceTest(unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        environment=patch.dict(os.environ,{'DENTRO_DATA_DIR':str(self.root),'DENTRO_DOWNLOAD_RESERVE_BYTES':'0'})
        environment.start();self.addCleanup(environment.stop)
        self.repo=self.repository(self.root/'test.sqlite')

    def document(self,digest='a'*64,url='https://publisher.example.org/one.pdf'):
        return {'sha256':digest,'url':url,'archive_key':'source/'+digest,
            'media_type':'application/pdf','status':'pending','pages':[]}

    def retain(self,source='source',documents=None,checked='2026-11-13T12:00:00Z',**extra):
        observation={'url':'https://publisher.example.org/contest','title':'Official publication',
            'documents':[self.document()] if documents is None else documents}
        return self.repo.record_source_run(source,{'status':'partial','checked_at':checked,'observations':[observation],**extra})

    def references(self):
        with self.repo.connection() as db:
            return [dict(r) for r in db.execute('SELECT * FROM source_document_references ORDER BY observation_id,document_url')]

    def test_two_files_and_both_ingestion_branches_keep_exact_origins(self):
        for mode in ('0','1'):
            with self.subTest(mode=mode),patch.dict(os.environ,{'DENTRO_PROGRESSIVE_EXTRACTION':mode}):
                run=self.retain(source='mode-'+mode,documents=[self.document(),self.document('b'*64,'https://publisher.example.org/two.pdf')])
            with self.repo.connection() as db:
                observation=db.execute('SELECT rowid FROM source_observations WHERE run_id=?',(run,)).fetchone()[0]
            rows=[r for r in self.references() if r['observation_id']==observation]
            self.assertEqual({(r['digest'],r['document_url'],r['source_id']) for r in rows},
                {('a'*64,'https://publisher.example.org/one.pdf','mode-'+mode),('b'*64,'https://publisher.example.org/two.pdf','mode-'+mode)})
            self.assertEqual(set(rows[0]),{'digest','observation_id','source_id','document_url'})

    def test_same_bytes_keep_both_sources_and_distinct_urls(self):
        self.retain('first',documents=[self.document(),self.document(url='https://publisher.example.org/mirror.pdf')])
        self.retain('second')
        self.assertEqual(len(self.references()),3)
        self.assertEqual({r['source_id'] for r in self.references()},{'first','second'})

    def test_duplicate_insert_coalesces_and_foreign_bindings_are_refused(self):
        self.retain(documents=[self.document(),self.document(),self.document('b'*64,'https://publisher.example.org/two.pdf')])
        before=self.references()
        row=before[0]
        self.assertEqual(len(before),2)
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_document_references VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                (row['digest'],row['observation_id'],row['source_id'],row['document_url']))
        for changes in ({'source_id':'foreign'},{'digest':'c'*64},{'document_url':'https://publisher.example.org/foreign.pdf'},
                        {'observation_id':row['observation_id']+1000},{'document_url':'https://publisher.example.org/two.pdf'}):
            bad={**row,**changes}
            with self.subTest(changes=changes),self.assertRaises(Exception) as error,self.repo.connection() as db:
                db.execute('INSERT INTO source_document_references VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                    (bad['digest'],bad['observation_id'],bad['source_id'],bad['document_url']))
            self.assertIn('Document reference does not match',str(error.exception))
        self.assertEqual(self.references(),before)

    def test_new_bytes_preserve_history_but_latest_ledger_selects_only_new_hash(self):
        self.retain()
        self.retain(documents=[self.document('b'*64)],checked='2026-11-14T12:00:00Z')
        self.retain(checked='2026-11-12T12:00:00Z')
        self.assertEqual({r['digest'] for r in self.references()},{'a'*64,'b'*64})
        with self.repo.connection() as db:
            current=db.execute('''SELECT r.digest FROM source_document_references r
                JOIN source_document_versions v ON v.source_id=r.source_id AND v.url=r.document_url AND v.sha256=r.digest''').fetchall()
            self.assertEqual([r['digest'] for r in current],['b'*64])

    def test_reclassification_retry_reuses_observation_and_references(self):
        run=self.retain()
        with self.repo.connection() as db:
            original=db.execute('SELECT rowid FROM source_observations WHERE run_id=?',(run,)).fetchone()[0]
        args={'collection_mode':'reclassification','reclassified_observation_id':original,'target_version':1,
            'extraction_archive_key':'source/'+'a'*64,'extraction_evidence_revision':'b'*64}
        first=self.retain(**args);second=self.retain(**args)
        self.assertEqual(first,second)
        self.assertEqual(len(self.references()),2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT run_id FROM source_document_versions').fetchone()[0],run)

    def test_observation_and_reference_rollback_together(self):
        with self.assertRaisesRegex(RuntimeError,'abort'),self.repo.connection() as db:
            run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                ('source','partial','2026-11-13T12:00:00Z','{}')).lastrowid
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                (run,json.dumps({'documents':[self.document()]})))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_document_references').fetchone()[0],1)
            raise RuntimeError('abort')
        self.assertEqual(self.references(),[])
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM source_observations').fetchone()[0],0)

    def test_malformed_or_unhashed_metadata_is_not_indexed(self):
        with self.repo.connection() as db:
            run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                ('source','partial','2026-11-13T12:00:00Z','{}')).lastrowid
            for documents in (None,{},[None,7,'broken',{},self.document('g'*64),self.document(url=''),self.document()]):
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',(run,json.dumps({'documents':documents})))
        self.assertEqual(len(self.references()),1)

    def test_referenced_identity_cannot_be_rewritten_but_content_can_be_enriched(self):
        self.retain();row=self.references()[0]
        with self.repo.connection() as db:
            observation=dict(db.execute('SELECT run_id,payload FROM source_observations WHERE rowid=?',(row['observation_id'],)).fetchone())
        mutations=[('UPDATE source_document_references SET source_id=? WHERE observation_id=?',('foreign',row['observation_id'])),
            ('DELETE FROM source_document_references WHERE observation_id=?',(row['observation_id'],)),
            ('DELETE FROM source_observations WHERE rowid=?',(row['observation_id'],)),
            ('UPDATE source_observations SET payload=? WHERE rowid=?',('{"documents":[]}',row['observation_id'])),
            ('UPDATE source_runs SET source_id=? WHERE id=?',('foreign',observation['run_id']))]
        for query,args in mutations:
            with self.subTest(query=query),self.assertRaises(Exception),self.repo.connection() as db:db.execute(query,args)
        data=json.loads(observation['payload']);data['documents'][0]['status']='extracted'
        data['documents'].append(self.document('b'*64))
        with self.repo.connection() as db:db.execute('UPDATE source_observations SET payload=? WHERE rowid=?',(json.dumps(data),row['observation_id']))
        self.assertEqual(len(self.references()),2)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class DocumentReferencePostgresTest(DocumentReferenceTest):
    repository=contracts.IngestionPostgresTest.repository

    def test_parent_source_lock_fences_reference_commit(self):
        import psycopg
        run=self.retain(documents=[])
        with psycopg.connect(self.repo.database_url) as blocker:
            blocker.execute('UPDATE source_runs SET source_id=%s WHERE id=%s',('other',run))
            with self.assertRaises(psycopg.errors.LockNotAvailable),self.repo.connection() as db:
                db.execute("SET LOCAL lock_timeout='200ms'")
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                    (run,json.dumps({'documents':[self.document()]})))
            blocker.rollback()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_observations').fetchone()[0],1)
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                (run,json.dumps({'documents':[self.document()]})))
        self.assertEqual([r['source_id'] for r in self.references()],['source'])


def seed_old_rows(db):
    db.execute("INSERT INTO users(id,username,password_hash,role,profile_text) VALUES (1,'old-user','fixture-hash','user','retained profile')")
    db.execute("INSERT INTO user_region_preferences VALUES (1,'{\"states\":[]}','2026-11-13')")
    run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
        ('old','partial','2026-11-13T00:00:00Z','{}')).lastrowid
    payload=json.dumps({'url':'https://publisher.example.org/old','documents':[
        {'url':'https://publisher.example.org/old.pdf','sha256':'a'*64}]})
    db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',(run,payload))
    db.execute('INSERT INTO source_document_versions VALUES (?,?,?,?)',('old','https://publisher.example.org/old.pdf','a'*64,run))
    return payload


def verify_migrated_rows(test,repo,payload):
    with repo.connection() as db:
        test.assertEqual(db.execute('SELECT payload FROM source_observations').fetchone()[0],payload)
        test.assertEqual(db.execute('SELECT profile_text FROM users WHERE id=1').fetchone()[0],'retained profile')
        test.assertEqual(db.execute('SELECT payload FROM user_region_preferences WHERE user_id=1').fetchone()[0],'{"states":[]}')
        test.assertEqual(db.execute('SELECT COUNT(*) FROM source_document_references').fetchone()[0],0)
        test.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_schema_versions WHERE version=57').fetchone()[0],1)
        test.assertEqual(db.execute('SELECT sha256 FROM source_document_versions').fetchone()[0],'a'*64)


class ReferenceMigrationSQLiteTest(unittest.TestCase):
    def test_upgrade_twice_preserves_old_rows_without_startup_backfill(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'old.sqlite'
            with sqlite3.connect(path) as db:
                # The legacy observation table really has an implicit rowid, not an id column.
                db.executescript('''
                    CREATE TABLE users(id INTEGER PRIMARY KEY,username TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'user',profile_text TEXT NOT NULL DEFAULT '');
                    CREATE TABLE user_region_preferences(user_id INTEGER PRIMARY KEY REFERENCES users(id),payload TEXT NOT NULL,updated_at TEXT NOT NULL);
                    CREATE TABLE source_runs(id INTEGER PRIMARY KEY,source_id TEXT NOT NULL,status TEXT NOT NULL,checked_at TEXT NOT NULL,result TEXT NOT NULL);
                    CREATE TABLE source_observations(run_id INTEGER NOT NULL REFERENCES source_runs(id),payload TEXT NOT NULL);
                    CREATE TABLE source_document_versions(source_id TEXT NOT NULL,url TEXT NOT NULL,sha256 TEXT NOT NULL,
                        run_id INTEGER NOT NULL REFERENCES source_runs(id),PRIMARY KEY(source_id,url));
                ''')
                payload=seed_old_rows(db)
            for _ in range(2):
                from app.legacy_sqlite import LegacySQLiteRepository
                repo=LegacySQLiteRepository(str(path));verify_migrated_rows(self,repo,payload)
            with repo.connection() as db:
                run=db.execute('SELECT id FROM source_runs').fetchone()[0]
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',(run,payload))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM source_document_references').fetchone()[0],1)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ReferenceMigrationPostgresTest(unittest.TestCase):
    def test_upgrade_twice_preserves_history_and_grants_existing_runtime_access(self):
        import copy
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository,Connection,SCHEMA,PLATFORM_SCHEMA,POSTGRES_ENROLLMENT_SCHEMA,row_factory
        from app.document_reference_schema import SCHEMA as REFERENCE_SCHEMA,POSTGRES as REFERENCE_POSTGRES
        schema='p03_old_'+uuid.uuid4().hex
        login='p03_app_'+uuid.uuid4().hex
        base=os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base,autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        url=make_conninfo(base,options='-csearch_path='+schema)
        with psycopg.connect(url,row_factory=row_factory) as raw:
            # These are the unchanged pre-P03 schema constants, not a schema-57 database downgraded for a test.
            raw.execute(SCHEMA);raw.execute(PLATFORM_SCHEMA);raw.execute(POSTGRES_ENROLLMENT_SCHEMA)
            self.assertEqual(raw.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0],56)
            self.assertIsNone(raw.execute("SELECT to_regclass('source_document_references')").fetchone()[0])
            raw.execute('CREATE TABLE application_schema_state(id INTEGER PRIMARY KEY CHECK(id=1),fingerprint TEXT NOT NULL)')
            fingerprint=hashlib.sha256((SCHEMA+PLATFORM_SCHEMA+POSTGRES_ENROLLMENT_SCHEMA).encode()).hexdigest()
            raw.execute('INSERT INTO application_schema_state VALUES (1,%s)',(fingerprint,))
            payload=seed_old_rows(Connection(raw))
            raw.execute("DO $$ BEGIN IF to_regrole('dentro_application') IS NULL THEN CREATE ROLE dentro_application NOLOGIN; END IF; END $$")
            raw.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB').format(sql.Identifier(login)))
            raw.execute(sql.SQL('GRANT dentro_application TO {}').format(sql.Identifier(login)))
            raw.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO dentro_application').format(sql.Identifier(schema)))
            raw.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {} TO dentro_application').format(sql.Identifier(schema)))
            raw.execute(sql.SQL('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA {} TO dentro_application').format(sql.Identifier(schema)))
        for _ in range(2):
            repo=PostgresRepository(url)
            # Also replay the DDL itself: a fingerprint short-circuit alone cannot prove idempotence.
            with psycopg.connect(url) as raw:
                raw.execute(sql.SQL('SET LOCAL search_path TO {},pg_catalog,pg_temp').format(sql.Identifier(schema)))
                raw.execute(REFERENCE_SCHEMA);raw.execute(REFERENCE_POSTGRES)
            verify_migrated_rows(self,repo,payload)
        app=copy.copy(repo);app.database_url=make_conninfo(url,user=login)
        with app.connection() as db:
            run=db.execute('SELECT id FROM source_runs').fetchone()[0]
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',(run,payload))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_document_references').fetchone()[0],1)
            config=db.execute("SELECT proconfig FROM pg_proc WHERE oid='document_reference_populate()'::regprocedure").fetchone()[0]
            self.assertIn(schema,config[0])
