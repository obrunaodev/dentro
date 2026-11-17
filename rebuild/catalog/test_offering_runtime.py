"""Exercise durable Cargo 2 evidence and matching on a cloned isolated iaia database."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event
from time import monotonic
import unittest
from uuid import UUID, uuid4

from rebuild.extraction.queue import StaleWork
from rebuild.listings.runner import connect
from . import test_contest_identity_runtime as opening_fixture
from .act_scope import withdraw_scope
from .contest_identity_store import assign_contest_identity, read_contest_identity
from .offering_store import assign_offering, match_reviewed_offering, read_offering
from .role_matching import Preference, Territory, it_vocabulary


_POLICY = Path(__file__).with_name('trf6_offering_policy.json')
_ROLE = (1472,1485)
_REGIME = (1283,1332)
_SIBLING = (1380,1390)
_EXAM_LOCATION = (1245,1283)


class OfferingRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = opening_fixture.ContestIdentityTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection
        cls.policy = json.loads(_POLICY.read_bytes())
        reference = opening_fixture.ROOT/'backend/reference_data/it_research.json'
        cls.vocabulary = it_vocabulary(json.loads(reference.read_bytes()))
        cls.preference = Preference(('ti',),(Territory('federal','31','3106200'),))

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def proofs(self, *, assigned=True, policy=None):
        chosen = self.policy if policy is None else policy
        source,run_id = self.fixture.admitted(policy=chosen)
        opening = self.fixture.review(source,run_id,(opening_fixture.OPENING,))
        if assigned:
            self.assertEqual(assign_contest_identity(self.connection,opening)['status'],'assigned')
        return (source,run_id),opening,self.fixture.review(source,run_id,(_ROLE,))

    def assign(self, opening, role, regime=None):
        return assign_offering(self.connection,opening,role,regime_proof_id=regime)

    def rows(self, role_proof):
        return self.connection.execute('''SELECT offering_id,opening_proof_id,regime_proof_id
            FROM public.dentro_iaia_offering WHERE role_proof_id=%s ORDER BY regime_proof_id NULLS FIRST''',
            (role_proof,)).fetchall()

    def test_actual_typed_role_retains_uuid_when_statute_receives_separate_proof(self):
        route,opening,role = self.proofs()
        self.assertEqual(read_offering(self.connection,opening,role)['reason'],'offering_unassigned')
        first = self.assign(opening,role)
        self.assertEqual(UUID(first['offering_id']).version,4)
        cite = first['observation']
        self.assertEqual(cite['role']['designation'],
                         {'code':2,'title':'Analista Judiciário','area':'Apoio Especializado','specialty':'Análise de Dados'})
        self.assertIsNone(cite['regime'])
        self.assertIsNone(cite['workplace'])
        before = match_reviewed_offering(self.connection,opening,role,self.preference,self.vocabulary)
        self.assertEqual(before['match']['admission'],'unresolved')
        regime = self.fixture.review(*route,(_REGIME,))
        second = self.assign(opening,role,regime)
        self.assertEqual(second['offering_id'],first['offering_id'])
        self.assertNotEqual(second['association_id'],first['association_id'])
        self.assertEqual(second['observation']['regime']['admission'],'concurso_estatutario')
        self.assertEqual(second['observation']['regime']['jurisdiction'],'federal')
        self.assertEqual([row[2] for row in self.rows(role)],[None,regime])
        latest = match_reviewed_offering(self.connection,opening,role,self.preference,self.vocabulary,regime_proof_id=regime)
        self.assertEqual((latest['lifecycle'],latest['selection_eligible']),('verification_pending',False))
        matching = latest['match']
        self.assertEqual((matching['admission'],matching['it_status'],matching['territorial_match'],matching['match']),
                         ('confirmed','unresolved','unresolved','unresolved'))
        self.assertIsNone(latest['observation']['workplace'])
        for action in ('assign','read'):
            cli = subprocess.run([sys.executable,'-m','rebuild.catalog.offering_cli',action,'--opening-proof',opening,
                                  '--role-proof',role,'--regime-proof',regime],capture_output=True,text=True,timeout=45)
            self.assertEqual(cli.returncode,0,cli.stderr)
            self.assertEqual(json.loads(cli.stdout),second)

    def test_sibling_exam_location_and_it_requirement_cannot_supply_role_or_regime(self):
        route,opening,role = self.proofs()
        for bounds in (_SIBLING,(1485,1509)):
            proof = self.fixture.review(*route,(bounds,))
            self.assertEqual(self.assign(opening,proof)['reason'],'unsupported_scoped_identity')
            self.assertEqual(self.rows(proof),[])
        exam = self.fixture.review(*route,(_EXAM_LOCATION,))
        self.assertEqual(self.assign(opening,role,exam)['reason'],'unsupported_scoped_identity')
        self.assertEqual(self.rows(role),[])

    def test_unassigned_opening_and_other_official_receipt_do_not_link(self):
        _,unassigned,role = self.proofs(assigned=False)
        other_route,opening,_ = self.proofs()
        other_regime = self.fixture.review(*other_route,(_REGIME,))
        self.assertEqual(self.assign(unassigned,role)['reason'],'contest_identity_unassigned')
        self.assertEqual(self.assign(opening,role)['reason'],'opening_and_offering_require_same_current_page')
        self.assertEqual(self.assign(unassigned,role,other_regime)['reason'],
                         'opening_and_offering_require_same_current_page')
        self.assertEqual(self.rows(role),[])

    def test_concurrent_duplicate_registration_retains_one_proof_tuple(self):
        _,opening,role = self.proofs()
        barrier = Barrier(2)

        def assign():
            with connect() as connection:
                barrier.wait(8)
                return assign_offering(connection,opening,role)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(assign) for _ in range(2)]
            first,second = (future.result(timeout=15) for future in futures)
        self.assertEqual(first,second)
        self.assertEqual(len(self.rows(role)),1)
        _,alias_opening,alias_role = self.proofs()
        alias = self.assign(alias_opening,alias_role)
        self.assertEqual(alias['offering_id'],first['offering_id'])
        self.assertNotEqual(alias['association_id'],first['association_id'])

    def test_explicit_publisher_requalification_keeps_prior_opening_history_and_uuid(self):
        previous_policy = json.loads(opening_fixture.POLICY.read_bytes())
        replacement_policy = json.loads(_POLICY.read_bytes())
        key = 'e2-verification-'+uuid4().hex
        for policy in (previous_policy,replacement_policy):
            policy['relationship']['publisher_key'] = key
        _,opening,role = self.proofs(policy=previous_policy)
        earlier = read_contest_identity(self.connection,opening)
        self.assertEqual(self.assign(opening,role)['reason'],'unsupported_scoped_identity')
        _,new_opening,new_role = self.proofs(policy=replacement_policy)
        with self.assertRaisesRegex(ValueError,'Direct C2 qualification is superseded'):
            read_contest_identity(self.connection,opening)
        historical, = self.connection.execute('''SELECT contest_id FROM public.dentro_iaia_contest_opening
            WHERE review_proof_id=%s''',(opening,)).fetchone()
        self.assertEqual(str(historical),earlier['contest_id'])
        self.assertEqual(self.assign(new_opening,new_role)['observation']['contest_id'],earlier['contest_id'])

    def test_each_review_withdrawal_prevents_inflight_and_following_assignment(self):
        for index in range(3):
            with self.subTest(withdrawn=('opening','role','regime')[index]):
                route,opening,role = self.proofs()
                regime = self.fixture.review(*route,(_REGIME,))
                self.verify_withdrawal(opening,role,regime,(opening,role,regime)[index])

    def verify_withdrawal(self, opening, role, regime, withdrawn):
        prepared,proceed,held,commit = (Event() for _ in range(4))
        queries, pids = [],{}

        def before_fence(query):
            if query.startswith("SELECT s.inputs->'direct'"):
                queries.append(query)
                if len(queries)==3:
                    prepared.set()
                    self.assertTrue(proceed.wait(8))

        def before_commit(query):
            if query.startswith('UPDATE public.dentro_iaia_act_scope'):
                held.set()
                self.assertTrue(commit.wait(8))

        def assign():
            with opening_fixture.ProbeConnection.observed(before_fence) as connection:
                pids['assign'] = connection.info.backend_pid
                return assign_offering(connection,opening,role,regime_proof_id=regime)

        def withdraw():
            with opening_fixture.ProbeConnection.observed(before_commit) as connection:
                pids['withdraw'] = connection.info.backend_pid
                withdraw_scope(connection,withdrawn,opening_fixture.ACTOR,'Isolated E2 review withdrawal')

        with ThreadPoolExecutor(max_workers=2) as pool:
            assignment = pool.submit(assign)
            try:
                self.assertTrue(prepared.wait(8))
                writer = pool.submit(withdraw)
                self.assertTrue(held.wait(8))
                proceed.set()
                deadline,blockers = monotonic()+5,[]
                while monotonic() < deadline and pids['withdraw'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['assign'],)).fetchone()
                    commit.wait(0.01)
                self.assertIn(pids['withdraw'],blockers)
            finally:
                proceed.set()
                commit.set()
            writer.result(timeout=8)
            with self.assertRaises(StaleWork):
                assignment.result(timeout=8)
        with self.assertRaises(StaleWork):
            self.assign(opening,role,regime)
        self.assertEqual(self.rows(role),[])
