"""Exercise official revision allocation and replay on the real isolated iaia event lane."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from threading import Barrier
import unittest
from uuid import uuid4

from rebuild.extraction.queue import StaleWork
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.catalog import test_contest_identity_runtime as contest_fixture
from rebuild.catalog import test_official_projection as reference_fixture
from rebuild.catalog.official_publisher import enqueue_official_reference
from rebuild.catalog.official_wire import decode_envelope
from rebuild.delivery.contract import canonical, digest


_CATALOG = Path(__file__).resolve().parent


class OfficialPublisherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = reference_fixture.OfficialProjectionTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def latest_receipt(self):
        result, = self.connection.execute('SELECT max(received_at) FROM public.dentro_iaia_official_outbox').fetchone()
        if result is None:
            return datetime.fromisoformat(self.fixture.retained.receipt['retrieved_at'])
        return result.astimezone(timezone.utc)

    def register_at(self, instant):
        # Only the acquisition boundary supplies a test timestamp. Bytes and proof processing are unchanged.
        retained = self.fixture.retained
        original = retained.receipt
        retained.receipt = {**original,'retrieved_at':instant.isoformat(timespec='microseconds')}
        try:
            return self.fixture.register()
        finally:
            retained.receipt = original

    def allocated(self):
        row = self.connection.execute("SELECT allocated FROM public.dentro_iaia_transfer_lane WHERE stream='iaia-events'").fetchone()
        return row[0] if row is not None else 0

    def official_count(self):
        return self.connection.execute('SELECT count(*) FROM public.dentro_iaia_official_outbox').fetchone()[0]

    def assert_stored(self, message, proofs, act, offering):
        source = act['observation']['source']
        row = self.connection.execute('''SELECT opening_proof_id,role_proof_id,offering_association_id,
            source_key,listing_key,route_generation,scan_id,run_id,native_policy_revision,
            origin_id,qualification_id,receipt_binding,received_at,
            evidence_digest,envelope,envelope_digest FROM public.dentro_iaia_official_outbox WHERE sequence=%s''',
            (message['sequence'],)).fetchone()
        run = self.connection.execute('''SELECT source_key,listing_key,route_generation,scan_id,run_id,policy_revision
            FROM public.dentro_iaia_native_run WHERE run_id=%s''',(source['run_id'],)).fetchone()
        payload = message['payload']
        self.assertEqual(row[:3],(*proofs[1:],offering['association_id']))
        self.assertEqual(row[3:9],run)
        self.assertEqual(row[9:13],(source['origin_id'],act['observation']['qualification_id'],source['receipt_binding'],
                                   datetime.fromisoformat(payload['source']['received_at'])))
        self.assertEqual(row[13],digest({key:value for key,value in payload.items() if key!='revision'}))
        self.assertEqual(row[14:],(message,digest(message)))
        self.assertEqual(decode_envelope(canonical(row[14])),message)

    def legacy_publish(self):
        fixture = json.loads((_CATALOG/'synthetic.json').read_bytes())['payload']
        payload = {**fixture,'contest_id':'legacy-producer-test-'+uuid4().hex,'revision':1}
        command = ('import json,sys; from database import connect; from publisher import publish'
                   '\nwith connect("iaia") as connection:\n'
                   '    result = publish(connection,json.load(sys.stdin),"SYNTHETIC")\n'
                   'print(json.dumps(result))')
        result = subprocess.run([sys.executable,'-c',command],cwd=_CATALOG,input=json.dumps(payload),
                                capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_concurrent_duplicate_and_v1_writer_share_one_dense_lane(self):
        _,proofs,_,act,offering = self.register_at(self.latest_receipt()+timedelta(seconds=1))
        floor,count = self.allocated(),self.official_count()
        barrier = Barrier(3)

        def official():
            with connect() as connection:
                barrier.wait(8)
                return enqueue_official_reference(connection,*proofs)

        def legacy():
            barrier.wait(8)
            return self.legacy_publish()

        with ThreadPoolExecutor(max_workers=3) as pool:
            one,two,v1 = (pool.submit(worker) for worker in (official,official,legacy))
            message,duplicate,other = (future.result(timeout=40) for future in (one,two,v1))
        self.assertEqual(message,duplicate)
        self.assertEqual({message['sequence'],other['sequence']},{floor+1,floor+2})
        self.assertEqual((self.allocated(),self.official_count()),(floor+2,count+1))
        self.assert_stored(message,proofs,act,offering)
        self.assertEqual(self.connection.execute('SELECT envelope FROM public.dentro_iaia_transfer_outbox WHERE sequence=%s',
                                               (other['sequence'],)).fetchone(),(other,))

    def test_new_current_receipt_advances_revision_and_older_proof_never_replaces_it(self):
        initial = self.latest_receipt()+timedelta(seconds=1)
        (source,_),first_proofs,_,_,_ = self.register_at(initial)
        first = enqueue_official_reference(self.connection,*first_proofs)
        _,next_proofs,_,next_act,next_offering = self.register_at(initial+timedelta(seconds=1))
        second = enqueue_official_reference(self.connection,*next_proofs)
        self.assertEqual(second['payload']['revision'],first['payload']['revision']+1)
        self.assertEqual(second['sequence'],first['sequence']+1)
        self.assertEqual(second['payload']['effective_scope'],first['payload']['effective_scope'])
        self.assert_stored(second,next_proofs,next_act,next_offering)
        self.assertEqual(enqueue_official_reference(self.connection,*first_proofs),first)
        for acquired in (initial,initial+timedelta(seconds=1)):
            _,unseen,_,_,_ = self.register_at(acquired)
            held = enqueue_official_reference(self.connection,*unseen)
            self.assertEqual(held['reason'],'official_receipt_order_unresolved')
        revoke(self.connection,source,'exact-page',1,'Isolated replacement source withdrawal')
        reads = []

        def observe(query):
            if 'WHERE contest_id=%s AND evidence_digest=%s' in query:
                reads.append(query)

        with contest_fixture.ProbeConnection.observed(observe) as connection:
            with self.assertRaises(StaleWork):
                enqueue_official_reference(connection,*first_proofs)
        self.assertEqual(reads,[])
        self.assertEqual(self.allocated(),second['sequence'])

    def test_failure_after_lane_update_rolls_back_revision_dependency_and_envelope(self):
        _,proofs,_,act,offering = self.register_at(self.latest_receipt()+timedelta(seconds=1))
        floor,count = self.allocated(),self.official_count()

        def fail(query):
            if query.startswith('UPDATE public.dentro_iaia_transfer_lane'):
                raise RuntimeError('Isolated official producer precommit failure')

        with contest_fixture.ProbeConnection.observed(fail) as connection:
            with self.assertRaisesRegex(RuntimeError,'Isolated official producer precommit failure'):
                enqueue_official_reference(connection,*proofs)
        self.assertEqual((self.allocated(),self.official_count()),(floor,count))
        message = enqueue_official_reference(self.connection,*proofs)
        self.assertEqual(message['sequence'],floor+1)
        self.assert_stored(message,proofs,act,offering)
