"""Test the shared delivery floor and three immutable outboxes on isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier, Event
from time import monotonic
import unittest
from uuid import uuid4

from psycopg import sql
from psycopg.errors import CheckViolation
from psycopg.types.json import Jsonb

from rebuild.institutions.sync import connect
from rebuild.catalog import test_contest_identity_runtime as contest_fixture
from rebuild.catalog import test_official_projection as projection_fixture
from rebuild.catalog.act_scope import withdraw_scope
from rebuild.catalog.delivery_outbox import DeliveryHeld, adopt_legacy_ack_prefix, commit_verified_ack, read_delivery_head
from rebuild.catalog.official_publisher import enqueue_official_reference
from rebuild.catalog.official_reconciliation import reconcile_authority_hold
from rebuild.delivery.contract import canonical, digest


def _ack(message):
    return {'schema_version':message['schema_version'],'receipt_id':str(uuid4()),'message_id':message['message_id'],
            'receiver':'vps-transfer','stream':'iaia-events','sequence':message['sequence'],'envelope_digest':digest(message),
            'durable_commit_id':str(uuid4()),'disposition':'applied'}


class DeliveryOutboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = projection_fixture.OfficialProjectionTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection
        cls.synthetic = json.loads(Path(__file__).with_name('synthetic.json').read_bytes())['payload']

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def legacy(self, sequence):
        payload = {**self.synthetic,'contest_id':str(uuid4()),'revision':1}
        return {'schema_version':'1.0.0','message_id':str(uuid4()),'kind':'catalog_revision','subject':'iaia-transfer',
                'audience':'vps-transfer','stream':'iaia-events','sequence':sequence,'payload':payload,'payload_digest':digest(payload)}

    def insert_legacy(self, message, receipt=None):
        self.connection.execute('''INSERT INTO public.dentro_iaia_transfer_outbox (
            sequence,message_id,envelope,envelope_digest,ack,acknowledged_at)
            VALUES (%s,%s,%s,%s,%s,CASE WHEN %s THEN clock_timestamp() END)''',
            (message['sequence'],message['message_id'],Jsonb(message),digest(message),
             Jsonb(receipt) if receipt is not None else None,receipt is not None))

    def seed(self, statuses):
        with self.connection.transaction():
            self.connection.execute("INSERT INTO public.dentro_iaia_transfer_lane VALUES ('iaia-events',0) ON CONFLICT DO NOTHING")
            base, = self.connection.execute("SELECT allocated FROM public.dentro_iaia_transfer_lane WHERE stream='iaia-events' FOR UPDATE").fetchone()
            results = []
            for index,saved in enumerate(statuses,base+1):
                message = self.legacy(index)
                receipt = _ack(message)
                self.insert_legacy(message,receipt if saved else None)
                results.append((message,receipt))
            self.connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",
                                    (base+len(statuses),))
        return results

    def head(self):
        return read_delivery_head(self.connection)

    def test_a_legacy_prefix_is_bounded_and_ahead_ack_stays_inert(self):
        base = self.head()['acknowledged_through']
        events = self.seed([True]*33+[False,True])
        pending,receipt = events[-2]
        ahead = events[-1][1]
        self.assertEqual(self.head()['reason'],'legacy_ack_pending_adoption')
        with self.assertRaises(ValueError):
            adopt_legacy_ack_prefix(self.connection,33)
        self.assertEqual(adopt_legacy_ack_prefix(self.connection),
                         {'acknowledged_through':base+32,'adopted':32,'reason':'limit_reached'})
        self.assertEqual(adopt_legacy_ack_prefix(self.connection),
                         {'acknowledged_through':base+33,'adopted':1,'reason':'pending_head'})
        self.assertEqual(self.head()['message'],pending)
        with self.assertRaisesRegex(DeliveryHeld,'receipt_not_at_head'):
            commit_verified_ack(self.connection,ahead)
        self.assertEqual(self.head()['acknowledged_through'],base+33)
        self.assertEqual(commit_verified_ack(self.connection,receipt)['acknowledged_through'],base+34)
        self.assertEqual(adopt_legacy_ack_prefix(self.connection),
                         {'acknowledged_through':base+35,'adopted':1,'reason':'empty'})
        self.assertEqual(commit_verified_ack(self.connection,events[0][1])['status'],'duplicate')
        changed = {**events[0][1],'receipt_id':str(uuid4())}
        with self.assertRaisesRegex(DeliveryHeld,'ack_conflict'):
            commit_verified_ack(self.connection,changed)

    def test_b_real_reference_and_withdrawal_share_order_with_legacy(self):
        legacy,legacy_ack = self.seed([False])[0]
        _,proofs,_,_,_ = self.fixture.register()
        reference = enqueue_official_reference(self.connection,*proofs)
        withdraw_scope(self.connection,proofs[2],contest_fixture.ACTOR,'Isolated delivery outbox proof withdrawal')
        withdrawal = reconcile_authority_hold(self.connection,proofs[0])
        late,late_ack = self.seed([True])[0]
        self.assertEqual([event['sequence'] for event in (legacy,reference,withdrawal,late)],
                         list(range(legacy['sequence'],legacy['sequence']+4)))
        self.assertEqual(self.head()['message'],legacy)
        with self.assertRaisesRegex(DeliveryHeld,'receipt_not_at_head'):
            commit_verified_ack(self.connection,_ack(withdrawal))
        self.assertEqual(commit_verified_ack(self.connection,legacy_ack)['status'],'acknowledged')
        self.assertEqual(adopt_legacy_ack_prefix(self.connection)['reason'],'official_head')
        self.assert_duplicate_holds(reference)

        barrier = Barrier(2)

        def snapshot():
            with connect() as connection:
                barrier.wait(8)
                return read_delivery_head(connection)

        with ThreadPoolExecutor(max_workers=2) as pool:
            snapshots = [pool.submit(snapshot) for _ in range(2)]
            first,second = (future.result(timeout=12) for future in snapshots)
        self.assertEqual(first,second)
        self.assertEqual(canonical(first['message']),canonical(reference))
        # Model a committed receiver ACK whose first response was lost before local commit.
        receipt = _ack(reference)
        replay = self.head()
        self.assertEqual(canonical(replay['message']),canonical(reference))
        self.assert_concurrent_ack(receipt)
        self.assertEqual(self.head()['message'],withdrawal)
        obsolete = {**receipt,'durable_commit_id':str(uuid4())}
        with self.assertRaisesRegex(DeliveryHeld,'ack_conflict'):
            commit_verified_ack(self.connection,obsolete)
        withdrawal_ack = _ack(withdrawal)
        self.assertEqual(commit_verified_ack(self.connection,withdrawal_ack)['status'],'acknowledged')
        self.assertEqual(self.connection.execute('SELECT ack FROM public.dentro_iaia_official_outbox WHERE sequence=%s',
                                                 (reference['sequence'],)).fetchone(),(receipt,))
        self.assertEqual(self.connection.execute('SELECT ack FROM public.dentro_iaia_official_withdrawal WHERE sequence=%s',
                                                 (withdrawal['sequence'],)).fetchone(),(withdrawal_ack,))
        self.assertEqual(self.head()['reason'],'legacy_ack_pending_adoption')
        self.assertEqual(commit_verified_ack(self.connection,withdrawal_ack)['status'],'duplicate')
        self.assertEqual(adopt_legacy_ack_prefix(self.connection)['acknowledged_through'],late['sequence'])
        self.assertEqual(commit_verified_ack(self.connection,late_ack)['status'],'duplicate')

    def assert_duplicate_holds(self, reference):
        duplicate = self.legacy(reference['sequence'])
        self.insert_legacy(duplicate)
        try:
            self.assertEqual(self.head()['reason'],'duplicate_sequence')
            with self.assertRaisesRegex(DeliveryHeld,'duplicate_sequence'):
                commit_verified_ack(self.connection,_ack(reference))
        finally:
            self.connection.execute('DELETE FROM public.dentro_iaia_transfer_outbox WHERE sequence=%s AND message_id=%s',
                                    (duplicate['sequence'],duplicate['message_id']))
        self.assertEqual(self.head()['message'],reference)

    def assert_concurrent_ack(self, receipt):
        first_wrote,release,second_started = Event(),Event(),Event()
        pids = {}

        def pause(query):
            if query.startswith('UPDATE public.dentro_iaia_transfer_lane SET acknowledged_through'):
                first_wrote.set()
                self.assertTrue(release.wait(8))

        def first():
            with contest_fixture.ProbeConnection.observed(pause) as connection:
                pids['first'] = connection.info.backend_pid
                return commit_verified_ack(connection,receipt)

        def second():
            with connect() as connection:
                pids['second'] = connection.info.backend_pid
                second_started.set()
                return commit_verified_ack(connection,receipt)

        with ThreadPoolExecutor(max_workers=2) as pool:
            written = pool.submit(first)
            try:
                self.assertTrue(first_wrote.wait(8))
                retry = pool.submit(second)
                self.assertTrue(second_started.wait(8))
                deadline,blockers = monotonic()+5,[]
                while monotonic()<deadline and pids['first'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['second'],)).fetchone()
                    release.wait(0.01)
                self.assertIn(pids['first'],blockers)
            finally:
                release.set()
            self.assertEqual(written.result(timeout=8)['status'],'acknowledged')
            self.assertEqual(retry.result(timeout=8)['status'],'duplicate')

    def test_c_missing_corrupt_and_ahead_rows_never_advance(self):
        floor = self.head()['acknowledged_through']
        self.connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",(floor+1,))
        self.assertEqual(self.head()['reason'],'missing_sequence')
        message = self.legacy(floor+1)
        self.insert_legacy(message)
        receipt = _ack(message)
        self.connection.execute('UPDATE public.dentro_iaia_transfer_outbox SET envelope_digest=%s WHERE sequence=%s',
                                ('0'*64,message['sequence']))
        self.assertEqual(self.head()['reason'],'stored_envelope_mismatch')
        reference, = self.connection.execute('SELECT envelope FROM public.dentro_iaia_official_outbox ORDER BY sequence LIMIT 1').fetchone()
        wrong_version = {**reference,'sequence':message['sequence'],'message_id':message['message_id']}
        for wrong, reason in (({**message,'sequence':floor+2},'stored_envelope_mismatch'),
                              ({**message,'message_id':str(uuid4())},'stored_envelope_mismatch'),
                              (wrong_version,'invalid_stored_envelope')):
            self.connection.execute('UPDATE public.dentro_iaia_transfer_outbox SET envelope=%s,envelope_digest=%s WHERE sequence=%s',
                                    (Jsonb(wrong),digest(wrong),message['sequence']))
            self.assertEqual(self.head()['reason'],reason)
        self.connection.execute('UPDATE public.dentro_iaia_transfer_outbox SET envelope=%s,envelope_digest=%s WHERE sequence=%s',
                                (Jsonb(message),digest(message),message['sequence']))
        self.connection.execute('UPDATE public.dentro_iaia_transfer_outbox SET ack=%s,acknowledged_at=clock_timestamp() WHERE sequence=%s',
                                (Jsonb({**receipt,'envelope_digest':'a'*64}),message['sequence']))
        self.assertEqual(adopt_legacy_ack_prefix(self.connection)['reason'],'invalid_saved_ack')
        self.assertEqual(self.head()['acknowledged_through'],floor)
        self.connection.execute('UPDATE public.dentro_iaia_transfer_outbox SET ack=NULL,acknowledged_at=NULL WHERE sequence=%s',
                                (message['sequence'],))
        self.assertEqual(self.head()['message'],message)
        self.assertEqual(commit_verified_ack(self.connection,receipt)['status'],'acknowledged')

    def test_sql_enforces_bounds_on_both_official_ack_records(self):
        for name in ('dentro_iaia_official_outbox','dentro_iaia_official_withdrawal'):
            table = sql.Identifier('public',name)
            sequence,receipt = self.connection.execute(sql.SQL('SELECT sequence,ack FROM {} ORDER BY sequence LIMIT 1')
                                                       .format(table)).fetchone()
            with self.assertRaises(CheckViolation):
                self.connection.execute(sql.SQL('UPDATE {} SET ack=%s WHERE sequence=%s').format(table),
                                        (Jsonb({'oversized':'x'*4096}),sequence))
            with self.assertRaises(CheckViolation):
                self.connection.execute(sql.SQL('UPDATE {} SET acknowledged_at=NULL WHERE sequence=%s').format(table),
                                        (sequence,))
            self.assertEqual(self.connection.execute(sql.SQL('SELECT ack FROM {} WHERE sequence=%s').format(table),
                                                     (sequence,)).fetchone(),(receipt,))

    def test_d_floor_and_receipt_rollback_together(self):
        message,receipt = self.seed([False])[0]

        def interrupt(query):
            if query.startswith('UPDATE public.dentro_iaia_transfer_lane SET acknowledged_through'):
                raise RuntimeError('Isolated ACK transaction interruption')

        with contest_fixture.ProbeConnection.observed(interrupt) as connection:
            with self.assertRaisesRegex(RuntimeError,'Isolated ACK transaction interruption'):
                commit_verified_ack(connection,receipt)
        self.assertEqual(self.head()['message'],message)
        self.assertEqual(self.head()['acknowledged_through'],message['sequence']-1)
        self.assertEqual(commit_verified_ack(self.connection,receipt)['status'],'acknowledged')
        self.assertEqual(self.head()['status'],'empty')
