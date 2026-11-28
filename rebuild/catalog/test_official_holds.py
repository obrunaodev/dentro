"""Exercise exact iaia hold capture and head lookups against current official references."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
import unittest
from uuid import uuid4

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.listings.routes import current, recover, revoke
from rebuild.listings.runner import run
from rebuild.catalog import test_contest_identity_runtime as contest_fixture
from rebuild.catalog import test_offering_runtime as offering_fixture
from rebuild.catalog import test_official_publisher as publisher_fixture
from rebuild.catalog.act_scope import withdraw_scope
from rebuild.catalog.contest_identity_store import assign_contest_identity
from rebuild.catalog.official_holds import read_official_holds
from rebuild.catalog.official_publisher import enqueue_official_reference
from rebuild.catalog.opening_act_store import assign_opening_act


class OfficialHoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = publisher_fixture.OfficialPublisherTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection
        cls.reference = cls.fixture.fixture

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def publish(self):
        route,proofs,_,_,_ = self.fixture.register_at(self.fixture.latest_receipt()+timedelta(seconds=1))
        return route,proofs,enqueue_official_reference(self.connection,*proofs)

    def state(self, message):
        payload = message['payload']
        result = read_official_holds(self.connection,payload['contest_id'])
        self.assertEqual((result['revision'],result['sequence']),(payload['revision'],message['sequence']))
        return result

    def withdraw(self, proof):
        return withdraw_scope(self.connection,proof,contest_fixture.ACTOR,'Isolated official review withdrawal')

    def test_old_review_holds_do_not_attach_to_the_latest_reference(self):
        _,first_proofs,first = self.publish()
        _,head_proofs,head = self.publish()
        self.assertEqual(head['payload']['revision'],first['payload']['revision']+1)
        self.assertEqual(head['payload']['effective_scope'],first['payload']['effective_scope'])
        self.assertTrue(self.withdraw(first_proofs[1])['withdrawn'])
        self.assertEqual(self.state(head)['status'],'no_captured_hold')
        self.assertEqual(self.state(head)['causes'],[])
        self.assertEqual(self.connection.execute('''SELECT kind FROM public.dentro_iaia_official_hold WHERE review_proof_id=%s''',
                                                  (first_proofs[1],)).fetchone(),('review_withdrawn',))
        before = self.fixture.allocated(),self.fixture.official_count()
        for proof in head_proofs[1:]:
            self.assertTrue(self.withdraw(proof)['withdrawn'])
            self.assertFalse(self.withdraw(proof)['withdrawn'])
        status = self.state(head)
        self.assertEqual(status['status'],'captured_hold')
        self.assertEqual([(cause['kind'],cause['dependency']) for cause in status['causes']],
                         [('review_withdrawn',{'review_proof_id':proof}) for proof in head_proofs[1:]])
        self.assertEqual((self.fixture.allocated(),self.fixture.official_count()),before)
        self.assertEqual(read_official_holds(self.connection,str(uuid4()))['status'],'no_captured_hold')

    def test_route_changes_capture_only_the_previous_active_generation(self):
        (source,_),_,first = self.publish()
        generation,_,inputs = current(self.connection,source,'exact-page')
        revised = {**inputs,'revision':inputs['revision']+1}
        publication = inputs['direct']['policy']['reader']['publication_date']
        replacement = recover(self.connection,source,'exact-page',generation,revised,publication)
        self.assertEqual(replacement,generation+1)
        self.assertEqual(recover(self.connection,source,'exact-page',generation,revised,publication),replacement)
        replaced = self.state(first)['causes']
        self.assertEqual([(row['kind'],row['dependency']) for row in replaced],
                         [('route_replaced',{'source_key':source,'listing_key':'exact-page','route_generation':generation})])

        head = self.publish_replacement(source,revised,replacement)
        self.assertEqual(head['payload']['revision'],first['payload']['revision']+1)
        self.assertEqual(self.state(head)['status'],'no_captured_hold')
        inactive = revoke(self.connection,source,'exact-page',replacement,'Isolated route revocation')
        self.assertEqual(revoke(self.connection,source,'exact-page',inactive,'Already inactive in this fixture'),inactive+1)
        causes = self.state(head)['causes']
        self.assertEqual([(row['kind'],row['dependency']) for row in causes],
                         [('route_revoked',{'source_key':source,'listing_key':'exact-page','route_generation':replacement})])
        rows = self.connection.execute('''SELECT route_generation FROM public.dentro_iaia_official_hold
            WHERE source_key=%s AND listing_key='exact-page' ORDER BY route_generation''',(source,)).fetchall()
        self.assertEqual(rows,[(generation,),(replacement,)])

    def publish_replacement(self, source, inputs, generation):
        retained = self.reference.retained
        received = (self.fixture.latest_receipt()+timedelta(seconds=1)).isoformat(timespec='microseconds')

        def fetch(url, allowed, deadline, *, max_bytes):
            self.assertEqual((url,allowed),(inputs['pages'][0],inputs['pages']))
            return {**retained.receipt,'retrieved_at':received,'raw':retained.raw}

        run(self.connection,source,'exact-page',inputs,route_generation=generation,fetcher=fetch)
        version = eligible(self.connection,source,'exact-page',1)[0]
        promote(self.connection,retained.client,source,'exact-page',*version)
        run_id = retained.checkpoint(source,version,retained.raw)
        opening = retained.review(source,run_id,(contest_fixture.OPENING,))
        role = retained.review(source,run_id,(offering_fixture._ROLE,))
        contest = assign_contest_identity(self.connection,opening)['contest_id']
        self.reference.offerings.assign(opening,role)
        assign_opening_act(self.connection,contest,opening)
        return enqueue_official_reference(self.connection,contest,opening,role)

    def test_insertion_failure_rolls_back_both_authority_writers(self):
        (source,_),proofs,head = self.publish()
        generation,policy,inputs = current(self.connection,source,'exact-page')

        def interrupt(query):
            if query.startswith('INSERT INTO public.dentro_iaia_official_hold'):
                raise RuntimeError('Isolated precommit hold insertion failure')

        for action in (
            lambda connection:withdraw_scope(connection,proofs[2],contest_fixture.ACTOR,'Isolated rollback case'),
            lambda connection:revoke(connection,source,'exact-page',generation,'Isolated rollback case'),
        ):
            with contest_fixture.ProbeConnection.observed(interrupt) as connection:
                with self.assertRaisesRegex(RuntimeError,'Isolated precommit hold insertion failure'):
                    action(connection)
            self.assertEqual(self.state(head)['status'],'no_captured_hold')
            self.assertEqual(current(self.connection,source,'exact-page'),(generation,policy,inputs))
            self.assertEqual(self.connection.execute('SELECT revoked_at FROM public.dentro_iaia_act_scope WHERE proof_id=%s',
                                                    (proofs[2],)).fetchone(),(None,))
            self.assertEqual(enqueue_official_reference(self.connection,*proofs),head)

    def test_committed_review_and_cause_become_visible_together(self):
        _,proofs,head = self.publish()
        inserted,commit = Event(),Event()

        def pause(query):
            if query.startswith('INSERT INTO public.dentro_iaia_official_hold'):
                inserted.set()
                self.assertTrue(commit.wait(8))

        def write():
            with contest_fixture.ProbeConnection.observed(pause) as connection:
                return withdraw_scope(connection,proofs[2],contest_fixture.ACTOR,'Isolated concurrent review withdrawal')

        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(write)
            try:
                self.assertTrue(inserted.wait(8))
                self.assertEqual(self.state(head)['status'],'no_captured_hold')
                self.assertEqual(self.connection.execute('SELECT revoked_at FROM public.dentro_iaia_act_scope WHERE proof_id=%s',
                                                        (proofs[2],)).fetchone(),(None,))
            finally:
                commit.set()
            self.assertTrue(writer.result(timeout=8)['withdrawn'])
        self.assertEqual(self.state(head)['status'],'captured_hold')
        self.assertIsNotNone(self.connection.execute('SELECT revoked_at FROM public.dentro_iaia_act_scope WHERE proof_id=%s',
                                                     (proofs[2],)).fetchone()[0])
