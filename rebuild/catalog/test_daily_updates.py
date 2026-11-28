"""Verify bounded daily catalog reconciliation on isolated PostgreSQL 16."""

from unittest import TestCase, skipUnless
from unittest.mock import patch
import os

from rebuild.catalog import test_dynamic_offering_runtime as offerings
from rebuild.catalog import test_official_holds as fixtures
from rebuild.catalog.contest_identity_store import read_contest_identity
from rebuild.catalog.daily_updates import _LOCK, deliver_once, reconcile_once
from rebuild.catalog.official_holds import read_official_holds
from rebuild.catalog.official_publisher import enqueue_official_reference
from rebuild.catalog.opening_act_store import assign_opening_act
from rebuild.institutions.sync import connect


@skipUnless(os.environ.get('DENTRO_DAILY_CATALOG_TEST')=='1','Isolated daily catalog database required')
class DailyCatalogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = fixtures.OfficialHoldTests()
        cls.fixture.setUpClass()
        cls.db = cls.fixture.connection

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def setUp(self):
        self.db.execute("UPDATE public.dentro_iaia_catalog_recheck_cursor SET next_cycle_at='-infinity'")

    def publish_distinct(self):
        fixture = offerings.DynamicOfferingTests()
        fixture.retained,fixture.connection = self.fixture.reference.retained,self.db
        sequence = self.fixture.fixture.allocated()
        route,words,opening = fixture.synthetic(serial=3100+sequence,official_page=500+sequence)
        offering = fixture.prove(route,words,offerings._ROLE)
        contest = read_contest_identity(self.db,opening)['contest_id']
        self.fixture.reference.offerings.assign(opening,offering)
        assign_opening_act(self.db,contest,opening)
        proofs = (contest,opening,offering)
        return proofs,enqueue_official_reference(self.db,*proofs)

    def test_sweep_resumes_past_one_row_then_retries_without_duplicate_withdrawal(self):
        first_proofs,first = self.publish_distinct()
        second_proofs,second = self.publish_distinct()
        self.fixture.withdraw(first_proofs[2])
        self.fixture.withdraw(second_proofs[2])
        with connect() as other:
            self.db.execute('SELECT pg_advisory_lock(%s)',(_LOCK,))
            try:
                self.assertEqual(reconcile_once(other,limit=1),{'status':'busy'})
            finally:
                self.db.execute('SELECT pg_advisory_unlock(%s)',(_LOCK,))
            result = reconcile_once(other,limit=1)
        self.assertEqual(result['references'],[{'status':'hold_queued','kind':'official',
            'reference_sequence':first['sequence'],'sequence':second['sequence']+1}])
        self.assertEqual(read_official_holds(self.db,second_proofs[0])['status'],'captured_hold')
        with connect() as restarted:
            result = reconcile_once(restarted,limit=1)
        self.assertEqual(result['references'],[{'status':'hold_queued','kind':'official',
            'reference_sequence':second['sequence'],'sequence':second['sequence']+2}])
        self.assertEqual(reconcile_once(self.db)['status'],'cycle_complete')
        self.assertEqual(reconcile_once(self.db)['status'],'waiting')
        self.db.execute("UPDATE public.dentro_iaia_catalog_recheck_cursor SET next_cycle_at='-infinity'")
        self.assertEqual(reconcile_once(self.db)['status'],'cycle_complete')
        self.assertEqual(self.fixture.fixture.allocated(),second['sequence']+2)

    def test_new_references_cannot_prevent_revisiting_older_revoked_evidence(self):
        old_proofs,old = self.publish_distinct()
        later_proofs,later = self.publish_distinct()
        self.fixture.withdraw(later_proofs[2])
        first, = reconcile_once(self.db,limit=1)['references']
        self.assertEqual(first['reference_sequence'],later['sequence'])
        self.fixture.withdraw(old_proofs[2])
        incoming,_ = self.publish_distinct()
        self.fixture.withdraw(incoming[2])
        self.assertEqual(reconcile_once(self.db,limit=1)['status'],'cycle_complete')
        self.db.execute("UPDATE public.dentro_iaia_catalog_recheck_cursor SET next_cycle_at='-infinity'")
        newly_held, = reconcile_once(self.db,limit=1)['references']
        self.assertEqual(newly_held['reference_sequence'],old['sequence'])
        self.assertEqual(read_official_holds(self.db,incoming[0])['status'],'captured_hold')
        reconcile_once(self.db)
        self.assertEqual(reconcile_once(self.db)['status'],'cycle_complete')


class DeliverySliceTests(TestCase):
    def test_private_head_waits_without_a_catalog_retry_or_skip(self):
        items = [{'status':'acknowledged','sequence':1},
                 {'status':'held','sequence':2,'reason':'private_head_requires_private_delivery'}]
        with patch('rebuild.catalog.publisher.send_mixed_once', side_effect=items) as transport:
            result = deliver_once(None,'http://api:8000',limit=4)
        self.assertEqual(result,{'status':'held','delivery':items})
        self.assertEqual(transport.call_count,2)
