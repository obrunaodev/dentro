"""Exercise authority withdrawal format, lane ordering, and immutable proofs on isolated iaia."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic
import unittest
from uuid import uuid4

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.listings.routes import current, recover, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.catalog import official_hold_wire, official_wire
from rebuild.catalog import test_contest_identity_runtime as contest_fixture
from rebuild.catalog import test_offering_runtime as offering_fixture
from rebuild.catalog import test_official_holds as hold_fixture
from rebuild.catalog import test_official_wire as wire_fixture
from rebuild.catalog.contest_identity_store import assign_contest_identity
from rebuild.catalog.official_holds import read_official_holds
from rebuild.catalog.official_publisher import enqueue_official_reference
from rebuild.catalog.official_reconciliation import reconcile_authority_hold
from rebuild.catalog.opening_act_store import assign_opening_act
from rebuild.delivery.contract import ContractError, canonical, digest


class AuthorityWithdrawalWireTests(unittest.TestCase):
    def test_old_and_new_versions_use_separate_exact_contracts(self):
        reference = wire_fixture._reference()
        prior = wire_fixture._envelope(reference)
        payload = {key:reference[key] for key in ('contest_id','effective_scope','source','source_checked_at')}
        payload.update(variant='withdrawal',reason='authority_hold',revision=reference['revision']+1,
                       proof=reference['offering']['proof'],cause={'kind':'review_withdrawn',
                       'reference_revision':reference['revision'],'reference_payload_digest':digest(reference)})
        message = {**prior,'schema_version':official_hold_wire.VERSION,'payload':payload,'payload_digest':digest(payload)}
        self.assertEqual(official_hold_wire.decode_envelope(canonical(message)),message)
        self.assertEqual(official_hold_wire.validate_reference_binding(payload,reference),payload)
        self.assertEqual(canonical(official_wire.decode_envelope(canonical(prior))),canonical(prior))
        with self.assertRaises(ContractError):
            official_wire.decode_envelope(canonical(message))
        with self.assertRaises(ContractError):
            official_hold_wire.decode_envelope(canonical(prior))
        with self.assertRaises(ContractError):
            official_hold_wire.validate_payload({**payload,'effective_scope':{'kind':'contest','act_id':reference['effective_scope']['act_id']}})
        for key,value in (('kind','route_replaced'),('reference_revision',2),('reference_payload_digest','0'*64)):
            changed = {**payload,'cause':{**payload['cause'],key:value}}
            with self.subTest(key=key),self.assertRaises(ContractError):
                official_hold_wire.validate_reference_binding(changed,reference)
        changed = {**payload,'source':{**payload['source'],'receipt_binding':'f'*64}}
        with self.assertRaises(ContractError):
            official_hold_wire.validate_reference_binding(changed,reference)


class AuthorityWithdrawalRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.holds = hold_fixture.OfficialHoldTests()
        cls.holds.setUpClass()
        cls.connection = cls.holds.connection
        cls.fixture = cls.holds.fixture

    @classmethod
    def tearDownClass(cls):
        cls.holds.tearDownClass()

    def assert_withdrawal(self, message, old, kind, proof):
        payload,reference = message['payload'],old['payload']
        self.assertEqual(message['schema_version'],'2.1.0')
        self.assertEqual(payload['revision'],reference['revision']+1)
        self.assertEqual(payload['proof'],reference[proof]['proof'])
        self.assertEqual((payload['source'],payload['source_checked_at']),(reference['source'],reference['source_checked_at']))
        self.assertEqual(payload['cause'],{'kind':kind,'reference_revision':reference['revision'],
                                          'reference_payload_digest':old['payload_digest']})
        self.assertEqual(official_hold_wire.validate_reference_binding(payload,reference),payload)
        self.assertEqual(official_hold_wire.decode_envelope(canonical(message)),message)

    def test_newer_reference_commits_before_reconciler_acquires_lane(self):
        _,old_proofs,old = self.holds.publish()
        self.assertTrue(self.holds.withdraw(old_proofs[2])['withdrawn'])
        _,fresh,_,_,_ = self.fixture.register_at(self.fixture.latest_receipt()+timedelta(seconds=1))
        preparing,proceed = Event(),Event()

        def pause(query):
            if query.startswith('INSERT INTO public.dentro_iaia_transfer_lane'):
                preparing.set()
                self.assertTrue(proceed.wait(8))

        def reconcile():
            with contest_fixture.ProbeConnection.observed(pause) as connection:
                return reconcile_authority_hold(connection,old_proofs[0])

        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(reconcile)
            try:
                self.assertTrue(preparing.wait(8))
                new = enqueue_official_reference(self.connection,*fresh)
            finally:
                proceed.set()
            state = writer.result(timeout=8)
        self.assertEqual(state['status'],'no_captured_hold')
        self.assertEqual((state['revision'],state['sequence']),(old['payload']['revision']+1,old['sequence']+1))
        self.assertEqual(state['sequence'],new['sequence'])
        self.assertEqual(self.fixture.allocated(),new['sequence'])

    def test_route_reconciliation_preserves_opening_proof_and_rolls_back(self):
        for kind in ('route_revoked','route_replaced'):
            with self.subTest(kind=kind):
                (source,_),proofs,old = self.holds.publish()
                generation,_,inputs = current(self.connection,source,'exact-page')
                if kind=='route_revoked':
                    revoke(self.connection,source,'exact-page',generation,'Isolated route recall')
                else:
                    revised = {**inputs,'revision':inputs['revision']+1}
                    recover(self.connection,source,'exact-page',generation,revised,inputs['direct']['policy']['reader']['publication_date'])

                def interrupt(query):
                    if query.startswith('UPDATE public.dentro_iaia_transfer_lane'):
                        envelope, = connection.execute('''SELECT envelope FROM public.dentro_iaia_official_withdrawal
                            WHERE reference_sequence=%s''',(old['sequence'],)).fetchone()
                        self.assert_withdrawal(envelope,old,kind,'opening')
                        raise RuntimeError('Isolated authority withdrawal precommit failure')

                with contest_fixture.ProbeConnection.observed(interrupt) as connection:
                    with self.assertRaisesRegex(RuntimeError,'Isolated authority withdrawal precommit failure'):
                        reconcile_authority_hold(connection,proofs[0])
                self.assertEqual(self.fixture.allocated(),old['sequence'])
                self.assertEqual(read_official_holds(self.connection,proofs[0])['status'],'captured_hold')
                self.assertIsNone(self.connection.execute('''SELECT 1 FROM public.dentro_iaia_official_withdrawal
                    WHERE reference_sequence=%s''',(old['sequence'],)).fetchone())

    def test_cause_metadata_alone_cannot_recall_active_authority(self):
        for kind in ('review_withdrawn','route_revoked'):
            (source,_),proofs,old = self.holds.publish()
            if kind=='review_withdrawn':
                self.connection.execute('''INSERT INTO public.dentro_iaia_official_hold (kind,review_proof_id)
                    VALUES (%s,%s)''',(kind,proofs[2]))
            else:
                self.connection.execute('''INSERT INTO public.dentro_iaia_official_hold (kind,source_key,listing_key,route_generation)
                    VALUES (%s,%s,'exact-page',1)''',(kind,source))
            with self.assertRaisesRegex(ValueError,'Captured .* cause lacks its exact'):
                reconcile_authority_hold(self.connection,proofs[0])
            self.assertEqual(self.fixture.allocated(),old['sequence'])

    def requalify(self, source, generation, inputs):
        revised = {**inputs,'revision':inputs['revision']+1}
        reader = inputs['direct']['policy']['reader']
        next_generation = recover(self.connection,source,'exact-page',generation,revised,reader['publication_date'])
        retained = self.holds.reference.retained
        received = (self.fixture.latest_receipt()+timedelta(seconds=1)).isoformat(timespec='microseconds')

        def fetch(url, allowed, deadline, *, max_bytes):
            self.assertEqual((url,allowed),(reader['source_url'],[reader['source_url']]))
            return {**retained.receipt,'retrieved_at':received,'raw':retained.raw}

        run(self.connection,source,'exact-page',revised,route_generation=next_generation,fetcher=fetch)
        version = eligible(self.connection,source,'exact-page',1)[0]
        promote(self.connection,retained.client,source,'exact-page',*version)
        run_id = retained.checkpoint(source,version,retained.raw)
        opening = retained.review(source,run_id,(contest_fixture.OPENING,))
        role = retained.review(source,run_id,(offering_fixture._ROLE,))
        contest = assign_contest_identity(self.connection,opening)['contest_id']
        self.holds.reference.offerings.assign(opening,role)
        assign_opening_act(self.connection,contest,opening)
        return contest,opening,role

    def test_z_one_withdrawal_survives_retry_and_concurrent_requalification_waits(self):
        (source,_),proofs,old = self.holds.publish()
        # The role withdrawal is the earliest cause. Replacement of its route adds a second cause.
        self.holds.withdraw(proofs[2])
        generation,_,inputs = current(self.connection,source,'exact-page')
        fresh = self.requalify(source,generation,inputs)
        self.assertEqual(len(read_official_holds(self.connection,proofs[0])['causes']),2)
        holds_lane,proceed,writer_started = Event(),Event(),Event()
        pids = {}

        def pause(query):
            if query.startswith('WITH head AS MATERIALIZED'):
                holds_lane.set()
                self.assertTrue(proceed.wait(8))

        def reconcile():
            with contest_fixture.ProbeConnection.observed(pause) as connection:
                pids['withdrawal'] = connection.info.backend_pid
                return reconcile_authority_hold(connection,proofs[0])

        def publish():
            with connect() as connection:
                pids['reference'] = connection.info.backend_pid
                writer_started.set()
                return enqueue_official_reference(connection,*fresh)

        with ThreadPoolExecutor(max_workers=2) as pool:
            withdrawal = pool.submit(reconcile)
            try:
                self.assertTrue(holds_lane.wait(8))
                competing = pool.submit(publish)
                self.assertTrue(writer_started.wait(8))
                deadline,blockers = monotonic()+5,[]
                while monotonic() < deadline and pids['withdrawal'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['reference'],)).fetchone()
                    proceed.wait(0.01)
                self.assertIn(pids['withdrawal'],blockers)
            finally:
                proceed.set()
            message = withdrawal.result(timeout=8)
            held = competing.result(timeout=8)
        self.assertEqual(held['reason'],'official_withdrawal_requires_restoration_review')
        self.assert_withdrawal(message,old,'review_withdrawn','offering')
        self.assertEqual(message['sequence'],old['sequence']+1)
        with connect() as retry:
            self.assertEqual(reconcile_authority_hold(retry,proofs[0]),message)
        state = read_official_holds(self.connection,proofs[0])
        self.assertEqual((state['status'],state['sequence'],state['reference_sequence'],state['causes']),
                         ('withdrawal_enqueued',message['sequence'],old['sequence'],[]))
        self.assertEqual(self.fixture.allocated(),message['sequence'])
        self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_official_withdrawal
            WHERE reference_sequence=%s''',(old['sequence'],)).fetchone(),(1,))
