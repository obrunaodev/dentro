"""Verify reader authority during concurrent registry refresh and scope onboarding."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store, reader_intake, scope_onboarding
from rebuild.listings.reader_act_evidence import same_qualification
from rebuild.listings.source_url_registry import _record


@skipUnless(os.getenv('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated PostgreSQL required')
class ReaderQualificationFenceTests(TestCase):
    def setUp(self):
        self.dsn = os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN']
        self.db = psycopg.connect(self.dsn, autocommit=True)
        self.addCleanup(self.db.close)
        self.peer = psycopg.connect(self.dsn, autocommit=True)
        self.addCleanup(self.peer.close)
        nonce = uuid4()
        self.day = date(2040, 2, 10)
        self.city = f'31{nonce.int%100000:05d}'
        self.scope = 'municipal:executive:31:' + self.city
        self.root = dict(id='test-' + nonce.hex, kind='publication_directory',scope=self.scope,branch='executive')
        self.url = 'https://diario.example.gov.br/' + nonce.hex
        entity = dict(label='Prefeitura de Exemplo', entity_id='91', search_url=self.url)
        self.profile = dict(adapter='sigpub',entity_route=entity,hosts=['diario.example.gov.br'])
        self.target = dict(root=self.root,url=self.url,profile=self.profile)
        self.proof = dict(entity,verification='sigpub_entity_and_dated_article')
        self.payload = dict(root=self.root,root_url=self.url,adapter='sigpub',day=self.day.isoformat())
        self.inputs = digest(canonical([self.root,self.url,self.profile,self.day.isoformat()]))
        self.key = daily_store.enroll(self.db,'range',self.root['id'],self.target,self.day)
        _record(self.db,[self.scope],'diario',self.root['id'],self.day,self.url,self.proof)
        self.addCleanup(self.cleanup_rows)

    def cleanup_rows(self):
        with self.db.transaction():
            for table in ('scope_activation','official_source_discovery','official_source_history'):
                self.db.execute(f'DELETE FROM dentro_iaia_{table} WHERE scope=%s',(self.scope,))
            self.db.execute('DELETE FROM dentro_iaia_source_recheck_schedule WHERE schedule_key=%s',(self.key,))
            self.db.execute('DELETE FROM dentro_iaia_official_publisher WHERE url=%s',(self.url,))

    def authority(self,lock=False):
        return reader_intake.verified_target(self.db,self.root['id'],self.day,self.inputs,self.payload,lock=lock)

    def test_new_sample_preserves_proof_and_changed_entity_blocks(self):
        before = self.authority()
        _record(self.peer,[self.scope],'diario',self.root['id'],self.day+timedelta(days=1),self.url,
                dict(self.proof,original_url=self.url+'/another-issue',original_sha256='2'*64))
        with self.db.transaction():
            self.assertTrue(same_qualification(before,self.authority(lock=True)))
        _record(self.peer,[self.scope],'diario',self.root['id'],self.day+timedelta(days=2),self.url,
                dict(self.proof,entity_id='92'))
        with self.db.transaction(), self.assertRaisesRegex(ValueError,'qualification'):
            same_qualification(before,self.authority(lock=True))

    def test_onboarding_waits_for_registry_before_locking_reader_schedule(self):
        with TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=1) as pool:
            registry,profiles = Path(folder)/'roots.json',Path(folder)/'profiles.json'
            registry.write_text(json.dumps(dict(scope_bindings={self.scope:[dict(level='municipal',uf='31',city=self.city)]},
                                                branch_bindings={'executive':['executive']},roots=[dict(self.root,url=self.url)])))
            profiles.write_text(json.dumps(dict(version=1,profiles={self.root['id']:self.profile})))
            demand = dict(sequence=scope_onboarding.cursor(self.db)+1,scope=self.scope)
            with self.db.transaction():
                self.db.execute("SET LOCAL lock_timeout='600ms'")
                self.db.execute('SELECT pg_advisory_xact_lock_shared(1313093)')
                run = pool.submit(scope_onboarding.activate,self.peer,[demand],registry,profiles,self.day)
                until = monotonic()+5
                while not self.db.execute('SELECT %s=ANY(pg_blocking_pids(%s))',
                                          (self.db.info.backend_pid,self.peer.info.backend_pid)).fetchone()[0]:
                    if run.done():
                        run.result()
                        self.fail('Onboarding committed while publication held its registry fence')
                    if monotonic()>=until:
                        self.fail('Onboarding did not reach its registry fence')
                    sleep(0.01)
                self.assertEqual(self.authority(lock=True)['root'],self.root)
            self.assertEqual(run.result(timeout=5)[0]['roots'],{self.root['id']:'scheduled'})
