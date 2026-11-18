"""Exercise one original state source qualification on a disposable retained PostgreSQL copy."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg.conninfo import conninfo_to_dict

from rebuild.catalog import handoff_opening_authority as authority
from rebuild.catalog.contest_identity_store import read_contest_identity
from rebuild.catalog.test_contest_identity_runtime import ProbeConnection
from rebuild.extraction.queue import StaleWork
from rebuild.institutions.source import digest
from rebuild.listings.range_handoff import _checkpoint
from rebuild.listings.range_store import commit
from rebuild.listings.routes import revoke
from rebuild.listings.runner import connect
from rebuild.listings.store import StalePage


_EVIDENCE = Path(__file__).resolve().parents[2]/'docs/verification/dentro-rebuild/evidence'


@unittest.skipUnless('DENTRO_STATE_OPENING_CAPTURE' in os.environ,'requires the isolated retained state opening candidate')
class HandoffOpeningAuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        candidate = os.environ.get('DENTRO_STATE_OPENING_DISPOSABLE','')
        if not re.fullmatch(r'dentro-rebuild-b11-handoffauthorityproof[0-9a-z]+-iaia-db-1',candidate):
            raise unittest.SkipTest('requires an explicit disposable handoff authority database')
        dsn = conninfo_to_dict(os.environ.get('DATABASE_DSN',''))
        if (dsn!={'host':candidate,'port':'5432','dbname':'dentro_iaia','user':'dentro_iaia_app'}
                or any(os.environ.get(key) for key in ('PGHOSTADDR','PGSERVICE','PGSERVICEFILE'))):
            raise unittest.SkipTest('requires the disposable database by exact Docker hostname')
        cls.connection = connect()
        if cls.connection.info.host!=candidate:
            cls.connection.close()
            raise AssertionError('Connected backend differs from the disposable database hostname')
        capture = Path(os.environ['DENTRO_STATE_OPENING_CAPTURE'])
        cls.bodies = capture/'julho-validated/bodies'
        cls.page = (capture/'diario-p26-raw.txt').read_bytes()
        case = json.loads((_EVIDENCE/'emater-opening-page1-verified.json').read_bytes())['opening']
        cls.origin, cls.opening_proof = case['source']['origin_id'],case['proof_id']
        cls.receipt = case['current_receipt']
        cls.source = case['source']['source_key']
        cls.listing = 'official-opening-attachment'
        export = (capture/'julho-validated/checkpoints.jsonl').read_bytes().splitlines()
        entry, = [entry for row in export if (entry := _checkpoint(row)[0])['receipt_digest']
                  ==case['notice']['checkpoint_sha256']]
        cls.payload = entry['result']
        cls.reference = authority.RangeDay(entry['run_id'],cls.payload['root']['id'],date.fromisoformat(cls.payload['day']),
                                           entry['attempt'],entry['input_digest'],entry['receipt_digest'])
        cls.retain(cls.connection,cls.reference,cls.payload,1)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    @staticmethod
    def retain(connection, reference, payload, attempt):
        return commit(connection,reference.run_id,reference.root_id,reference.day,attempt,reference.input_digest,payload)

    def record(self, reference, *, connection=None, origin=None, page=None):
        return authority.record(self.connection if connection is None else connection,
                                self.origin if origin is None else origin,reference,self.bodies,
                                self.page if page is None else page,'isolated-review','Exact archived notice and issuer body')

    def test_actual_source_replays_exact_pending_issuer_evidence(self):
        first = self.record(self.reference)
        repeat = self.record(self.reference)
        self.assertFalse(repeat.pop('new_qualification'))
        first.pop('new_qualification')
        self.assertEqual(first,repeat)
        self.assertEqual(authority.read(self.connection,first['qualification_id']),first)
        self.assertEqual((first['status'],first['fact_approval']),('pending_issuer',False))
        notice = first['evidence']['notice']
        start,stop = notice['byte_range']
        self.assertEqual(digest(self.page[start:stop]),notice['excerpt_sha256'])
        self.assertEqual(first['evidence']['handoff']['current_receipt'],self.receipt)
        self.assertEqual(read_contest_identity(self.connection,self.opening_proof)['reason'],'unsupported_source_authority')

    def test_alternate_organizer_origin_and_print_substitution_rejected(self):
        mirror = 'c9780f72c31b4ee1d4cd2ecfca65fb0bc24326eacdd3801b69946cb5d70ae193'
        rows = self.connection.execute('''SELECT origin_id FROM public.dentro_iaia_public_document_origin
            WHERE content_digest=%s''',(mirror,)).fetchall()
        self.assertTrue(rows)
        for origin, in rows:
            with self.subTest(origin=origin),self.assertRaises((ValueError,StalePage,StaleWork)):
                self.record(self.reference,origin=origin)
        with self.assertRaisesRegex(ValueError,'precise raw page range'):
            self.record(self.reference,page=self.page+b' ')

    def test_changed_text_outside_reviewed_span_rejected_with_consistent_locator(self):
        inputs, = self.connection.execute('SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s',
                                          (self.receipt['scan_id'],)).fetchone()
        notice = inputs['handoff']['notice']
        location = notice['locator']
        start,stop = location['text_start'],location['text_end']
        self.assertGreater(start,0)
        raw = self.page.decode()
        changed = ('?' if raw[0]!='?' else '!')+raw[1:]
        self.assertEqual(changed[start:stop],notice['text'])
        altered = {**notice,'locator':{**location,'page_raw_text_sha256':digest(changed.encode())}}
        part,attachment,physical = authority._range_notice(self.payload,self.reference,altered)
        summary = authority._notice_evidence(altered,part,attachment,physical)
        with self.assertRaisesRegex(ValueError,'full original physical page'):
            authority._verify_print(self.bodies,changed.encode(),altered,part,summary)

    def test_wrong_root_and_changed_reference_digest_rejected(self):
        unrelated = replace(self.reference,root_id='isolated-other-publisher')
        self.retain(self.connection,unrelated,self.payload,1)
        with self.assertRaisesRegex(ValueError,'checked publisher root'):
            self.record(unrelated)
        for field in ('input_digest','receipt_digest'):
            with self.subTest(field=field),self.assertRaisesRegex(StaleWork,'Range day attempt or receipt'):
                self.record(replace(self.reference,**{field:'0'*64}))

    def test_new_attempt_supersedes_saved_qualification_and_inflight_work(self):
        independent = replace(self.reference,run_id=digest(uuid4().bytes))
        self.retain(self.connection,independent,self.payload,1)
        saved = self.record(independent)
        replacement = {**self.payload,'state':'blocked'}
        actual_run = subprocess.run
        reached,proceed = Event(),Event()

        def observe(*args,**kwargs):
            result = actual_run(*args,**kwargs)
            reached.set()
            self.assertTrue(proceed.wait(8))
            return result

        def paused_record():
            with connect() as connection:
                return self.record(independent,connection=connection)

        with patch.object(authority.subprocess,'run',observe),ThreadPoolExecutor(max_workers=1) as pool:
            attempt = pool.submit(paused_record)
            try:
                self.assertTrue(reached.wait(8))
                self.assertEqual(self.retain(self.connection,independent,replacement,2)[0],2)
            finally:
                proceed.set()
            with self.assertRaisesRegex(StaleWork,'Range day attempt or receipt'):
                attempt.result(timeout=8)
        with self.assertRaisesRegex(StaleWork,'Range day attempt or receipt'):
            authority.read(self.connection,saved['qualification_id'])
        self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_handoff_opening_authority
            WHERE range_run_id=%s''',(independent.run_id,)).fetchone(),(1,))

    def test_day_attempt_waits_while_authority_row_commits(self):
        independent = replace(self.reference,run_id=digest(uuid4().bytes))
        self.retain(self.connection,independent,self.payload,1)
        inserted,proceed,writer_ready = Event(),Event(),Event()
        pids = {}

        def observe(query):
            if query.startswith('INSERT INTO public.dentro_iaia_handoff_opening_authority'):
                inserted.set()
                self.assertTrue(proceed.wait(8))

        def registering():
            with ProbeConnection.observed(observe) as connection:
                pids['record'] = connection.info.backend_pid
                return self.record(independent,connection=connection)

        def replacing():
            with connect() as connection:
                pids['writer'] = connection.info.backend_pid
                writer_ready.set()
                return self.retain(connection,independent,{**self.payload,'state':'blocked'},2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            registration = pool.submit(registering)
            try:
                self.assertTrue(inserted.wait(8))
                writer = pool.submit(replacing)
                self.assertTrue(writer_ready.wait(8))
                deadline,blockers = monotonic()+4,[]
                while monotonic()<deadline and pids['record'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['writer'],)).fetchone()
                    proceed.wait(0.01)
                self.assertIn(pids['record'],blockers)
            finally:
                proceed.set()
            saved = registration.result(timeout=8)
            self.assertTrue(saved['new_qualification'])
            self.assertEqual(writer.result(timeout=8)[0],2)
        with self.assertRaises(StaleWork):
            authority.read(self.connection,saved['qualification_id'])

    def test_z_revoked_route_blocks_saved_and_new_evidence(self):
        saved = self.record(self.reference)
        revoke(self.connection,self.source,self.listing,self.receipt['generation'],'Isolated C authority withdrawal')
        with self.assertRaises(StalePage):
            authority.read(self.connection,saved['qualification_id'])
        with self.assertRaises(StalePage):
            self.record(self.reference)
        self.assertEqual(self.connection.execute('''SELECT evidence,issuer_state FROM public.dentro_iaia_handoff_opening_authority
            WHERE qualification_id=%s''',(saved['qualification_id'],)).fetchone(),(saved['evidence'],'pending_issuer'))
