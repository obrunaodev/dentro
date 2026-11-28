"""Exercise automatic historical reference publication on isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import os
from queue import Queue
from time import monotonic, sleep
from unittest import TestCase, skipUnless

from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.catalog import test_dynamic_offering_runtime as dynamic
from rebuild.catalog import test_official_projection as saved
from rebuild.catalog.act_scope import withdraw_scope
from rebuild.catalog.contest_identity_store import read_contest_identity
from rebuild.catalog.offering_store import assign_offering
from rebuild.catalog.official_publisher import enqueue_initial_official_reference, enqueue_official_reference
from rebuild.catalog.opening_act_store import assign_opening_act
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.catalog.reviewed_reference_updates import _LOCK, publish_once


@skipUnless(os.environ.get('DENTRO_DAILY_CATALOG_TEST')=='1','Isolated daily catalog database required')
class ReviewedReferenceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.retained = saved.OfficialProjectionTests()
        cls.retained.setUpClass()
        cls.db = cls.retained.connection

    @classmethod
    def tearDownClass(cls):
        cls.retained.tearDownClass()

    def setUp(self):
        self.db.execute('''UPDATE public.dentro_iaia_reviewed_reference_cursor SET after_created_at='-infinity',
            after_association=repeat('0',64),until_created_at=NULL,next_cycle_at='-infinity' WHERE singleton''')

    def _new_cycle(self):
        self.db.execute("UPDATE public.dentro_iaia_reviewed_reference_cursor SET next_cycle_at='-infinity'")

    def _synthetic_review(self, serial):
        fixture = dynamic.DynamicOfferingTests()
        fixture.retained,fixture.connection = self.retained.retained,self.db
        route,words,opening = fixture.synthetic(serial=serial,official_page=serial-6000)
        role = fixture.prove(route,words,dynamic._ROLE)
        contest = read_contest_identity(self.db,opening)['contest_id']
        return route,(contest,opening,role)

    def _synthetic(self, serial):
        route,(contest,opening,role) = self._synthetic_review(serial)
        assignment = self.retained.offerings.assign(opening,role)
        self.assertEqual(assignment['status'],'assigned',assignment)
        self.assertEqual(assign_opening_act(self.db,contest,opening)['status'],'assigned')
        return route,(contest,opening,role),assignment['association_id']

    def _stored(self, contest):
        return self.db.execute('''SELECT envelope FROM public.dentro_iaia_official_outbox
            WHERE contest_id=%s ORDER BY revision''',(contest,)).fetchall()

    def _sweep(self):
        outcomes = {}
        for _ in range(10):
            result = publish_once(self.db)
            if result['status']=='cycle_complete':
                return outcomes
            self.assertEqual(result['status'],'checked')
            outcomes.update((row['association_id'],row) for row in result['references'])
        self.fail('Isolated bounded sweep did not complete')

    def _retained_when_approved(self):
        _,contest,opening,role = self.retained.fixture.proofs()
        self._sweep()
        self.assertEqual(self._stored(contest),[])
        offering = self.retained.offerings.assign(opening,role)
        identity = offering['association_id']
        self._new_cycle()
        self.assertEqual(self._sweep()[identity]['status'],'skipped')
        self.assertEqual(self._stored(contest),[])
        act = assign_opening_act(self.db,contest,opening)
        return (contest,opening,role),act,offering

    def test_retained_dou_binding_waits_for_review_and_publishes_the_original_receipt_once(self):
        (contest,opening,role),act,offering = self._retained_when_approved()
        _,(same_contest,_,duplicate_role),_,_,duplicate = self.retained.register()
        self.assertEqual(same_contest,contest)
        identity = offering['association_id']
        self._new_cycle()
        outcomes = self._sweep()
        for binding in (identity,duplicate['association_id']):
            self.assertEqual(outcomes[binding]['reason'],'multiple_reviewed_references')
        self.assertEqual(self._stored(contest),[])
        withdrawn = withdraw_scope(self.db,duplicate_role,'isolated-reviewer','Duplicate route withdrawn')
        self.assertTrue(withdrawn['withdrawn'])
        self._new_cycle()
        outcome = self._sweep()[identity]
        self.assertEqual(outcome['status'],'revision_queued')
        (message,), = self._stored(contest)
        payload = message['payload']
        self.assertEqual((message['sequence'],payload['revision']),(outcome['sequence'],1))
        self.assertEqual(payload['effective_scope']['act_id'],act['act_id'])
        self.assertEqual(payload['effective_scope']['offering_id'],offering['offering_id'])
        receipt = self.retained.retained.receipt
        self.assertEqual(payload['source']['document_digest'],receipt['sha256'])
        self.assertEqual(payload['source_checked_at'],receipt['retrieved_at'].replace('+00:00','Z'))
        self.assertFalse(payload['view']['selection_eligible'])
        self.assertEqual(payload['offering']['specialty'],'Análise de Dados')
        self.assertEqual(enqueue_official_reference(self.db,contest,opening,role),message)
        self._new_cycle()
        self.assertEqual(self._sweep()[identity]['status'],'skipped')
        self.assertEqual(self._stored(contest),[(message,)])

    def test_bounded_sweep_restarts_and_never_publishes_a_revoked_route(self):
        route,stale,stale_id = self._synthetic(6101)
        _,current,current_id = self._synthetic(6102)
        revoke(self.db,route[0],'exact-page',1,'Isolated route withdrawal')
        self.db.execute('''INSERT INTO public.dentro_iaia_reviewed_reference_cursor (singleton,after_created_at)
            SELECT true,created_at FROM public.dentro_iaia_offering WHERE association_id=%s
            ON CONFLICT (singleton) DO UPDATE SET after_created_at=EXCLUDED.after_created_at''',(stale_id,))
        self.db.execute('SELECT pg_advisory_lock(%s)',(_LOCK,))
        try:
            with connect() as restarted:
                self.assertEqual(publish_once(restarted,limit=1),{'status':'busy'})
        finally:
            self.db.execute('SELECT pg_advisory_unlock(%s)',(_LOCK,))
        first, = publish_once(self.db,limit=1)['references']
        self.assertEqual(first,{'association_id':stale_id,'status':'awaiting_current_review'})
        _,later,later_id = self._synthetic(6103)
        with connect() as restarted:
            second, = publish_once(restarted,limit=1)['references']
            self.assertEqual((second['association_id'],second['status']),(current_id,'revision_queued'))
            self.assertEqual(publish_once(restarted,limit=1),{'status':'cycle_complete'})
            self.assertEqual(publish_once(restarted,limit=1),{'status':'waiting'})
        self.assertEqual(self._stored(stale[0]),[])
        self.assertEqual(self._stored(later[0]),[])
        self.assertEqual(len(self._stored(current[0])),1)
        self._new_cycle()
        self.assertEqual(self._sweep()[later_id]['status'],'revision_queued')

    def _after_scope_released(self, contest, operation):
        pids = Queue(maxsize=1)

        def other_session():
            with connect() as other:
                pids.put(other.info.backend_pid)
                return operation(other)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.db.transaction():
                lock_reference_scope(self.db,contest)
                result = pool.submit(other_session)
                pid = pids.get(timeout=5)
                deadline,blockers = monotonic()+3,[]
                while not blockers and not result.done() and monotonic()<deadline:
                    blockers, = self.db.execute('SELECT pg_blocking_pids(%s)',(pid,)).fetchone()
                    if not blockers:
                        sleep(0.01)
                self.assertEqual(blockers,[self.db.info.backend_pid])
                # The blocked publisher must leave the global lane free for other writers.
                self.db.execute("SELECT allocated FROM public.dentro_iaia_transfer_lane WHERE stream='iaia-events' FOR UPDATE NOWAIT")
            return result.result(timeout=5)

    def test_competing_enrollment_and_initial_publication_take_one_scope_before_the_lane(self):
        _,proofs = self._synthetic_review(6104)
        contest,opening,role = proofs
        offering = self._after_scope_released(contest,lambda c:assign_offering(c,opening,role))
        act = self._after_scope_released(contest,lambda c:assign_opening_act(c,contest,opening))
        self.assertEqual((offering['status'],act['status']),('assigned','assigned'))
        message = self._after_scope_released(contest,lambda c:enqueue_initial_official_reference(c,*proofs))
        self.assertEqual(message['payload']['effective_scope']['offering_id'],offering['offering_id'])
        self.assertFalse(message['payload']['view']['selection_eligible'])
