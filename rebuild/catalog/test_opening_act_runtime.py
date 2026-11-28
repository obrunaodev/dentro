"""Exercise the official contest opening act and its locked offering handoff on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import subprocess
import sys
from threading import Barrier, Event
from time import monotonic
import unittest
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from rebuild.extraction.queue import advance_policy, StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.catalog import test_act_identity_runtime as homologation
from rebuild.catalog import test_contest_identity_runtime as opening_fixture
from rebuild.catalog import test_offering_runtime as offering_fixture
from rebuild.catalog.act_identity_policy import authority_key
from rebuild.catalog.act_identity_store import assign_act_identity, read_act_identity
from rebuild.catalog.act_scope import withdraw_scope
from rebuild.catalog.contest_identity_store import assign_contest_identity, read_contest_identity
from rebuild.catalog.opening_act_store import assign_opening_act, read_opening_act, with_current_opening_act


class OpeningActRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = offering_fixture.OfferingRuntimeTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def proofs(self, *, assigned=True):
        route,opening,role = self.fixture.proofs(assigned=assigned)
        contest = read_contest_identity(self.connection,opening)['contest_id']
        return route,contest,opening,role

    def rows(self, proof):
        return self.connection.execute('''SELECT a.act_id,l.act_id
            FROM public.dentro_iaia_act_identity a LEFT JOIN public.dentro_iaia_opening_act l
            ON l.opening_proof_id=a.review_proof_id WHERE a.review_proof_id=%s''',(proof,)).fetchall()

    def test_actual_opening_and_homologation_get_distinct_act_ids_and_dates(self):
        _,contest,opening,_ = self.proofs()
        self.assertEqual(read_opening_act(self.connection,contest,opening)['reason'],'opening_act_unassigned')
        opened = assign_opening_act(self.connection,UUID(contest),opening)
        self.assertEqual(UUID(opened['act_id']).version,4)
        self.assertNotEqual(opened['act_id'],contest)
        self.assertEqual((opened['contest_id'],opened['contest_linkage']),(contest,'assigned'))
        evidence = opened['observation']
        identity = evidence['identity']
        self.assertEqual((identity['kind'],identity['number'],identity['act_identifier']),
                         ('opening','1','EDITAL Nº 1 - TRF DA 6ª REGIÃO'))
        self.assertEqual((identity['act_date'],identity['act_date_evidence']),('2024-10-10','printed_heading'))
        self.assertEqual(evidence['publication']['publication_date'],'2024-10-11')
        self.assertEqual(evidence['publication']['source_url'],json.loads(offering_fixture._POLICY.read_bytes())['reader']['source_url'])
        cite = evidence['citation']
        proof, = self.connection.execute('SELECT proof FROM public.dentro_iaia_act_scope WHERE proof_id=%s',(opening,)).fetchone()
        self.assertEqual((cite['review_proof_id'],cite['native_policy_revision']),(opening,proof['native_policy_revision']))
        self.assertEqual(cite['fragments'],proof['fragments'])
        self.assertEqual((cite['fragments'][0]['page'],cite['fragments'][0]['start'],cite['fragments'][0]['stop']),(1,910,1094))
        self.assertEqual(evidence['evidence_scope'],'opening_declaration')
        for action in ('assign','read'):
            cli = subprocess.run([sys.executable,'-m','rebuild.catalog.opening_act_cli',action,'--contest-id',contest,
                                  '--opening-proof',opening],capture_output=True,text=True,timeout=45)
            self.assertEqual(cli.returncode,0,cli.stderr)
            self.assertEqual(json.loads(cli.stdout),{**opened,'association':'replayed'})

        raw = homologation.DOCUMENT.read_bytes()
        policy = json.loads(homologation.POLICY.read_bytes())
        source,run_id = self.fixture.fixture.admitted(raw,policy)
        final_proof = self.fixture.fixture.review(source,run_id,homologation.WORD_RANGES)
        final = assign_act_identity(self.connection,final_proof)
        later = final['observation']['identity']
        self.assertEqual((later['kind'],later['number'],later['act_date']),('homologation','14','2025-07-30'))
        self.assertEqual(final['observation']['publication']['publication_date'],'2025-07-31')
        self.assertEqual(final['contest_linkage'],'pending')
        self.assertNotEqual(final['act_id'],opened['act_id'])
        self.assertEqual(read_act_identity(self.connection,final_proof)['act_id'],final['act_id'])
        self.assertEqual(assign_opening_act(self.connection,contest,final_proof)['reason'],'unsupported_scoped_identity')

    def test_concurrent_opening_proofs_share_one_act_id_and_each_association(self):
        proofs = [self.proofs()[1:3] for _ in range(2)]
        barrier = Barrier(2)

        def assign(item):
            with connect() as connection:
                barrier.wait(8)
                return assign_opening_act(connection,*item)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first,second = pool.map(assign,proofs)
        self.assertEqual(first['act_id'],second['act_id'])
        self.assertEqual(first['contest_id'],second['contest_id'])
        self.assertNotEqual(first['observation']['source']['origin_id'],second['observation']['source']['origin_id'])
        for _,proof in proofs:
            self.assertEqual([(str(a),str(b)) for a,b in self.rows(proof)],[(first['act_id'],first['act_id'])])

    def test_same_bare_serial_each_signed_contest_gets_a_stable_typed_act(self):
        source = self.fixture.fixture
        serial = str(10_000_000+uuid4().int%80_000_000)
        editions = [source.synthetic_document(serial,year=year) for year in (2024,2025)]
        proofs = [source.review(*source.admitted(raw,policy),((0,stop),)) for raw,policy,stop in editions*2]
        contests = [assign_contest_identity(self.connection,proof)['contest_id'] for proof in proofs]
        self.assertEqual(contests[:2],contests[2:])
        self.assertNotEqual(contests[0],contests[1])
        barrier = Barrier(len(proofs))

        def assign(item):
            with connect() as connection:
                barrier.wait(8)
                act = assign_opening_act(connection,*item)
                self.assertEqual(act['status'],'assigned',act)
                return act['act_id']

        with ThreadPoolExecutor(max_workers=len(proofs)) as pool:
            acts = list(pool.map(assign,zip(contests,proofs)))
        self.assertEqual(acts[:2],acts[2:])
        self.assertNotEqual(acts[0],acts[1])
        keys = self.connection.execute('''SELECT authority_key FROM public.dentro_iaia_act_identity
            WHERE review_proof_id=ANY(%s::char(64)[])''',(proofs,)).fetchall()
        self.assertEqual(len(keys),4)
        self.assertEqual(len(set(keys)),1)
        for contest,proof,act in zip(contests,proofs,acts):
            current = read_opening_act(self.connection,contest,proof)
            self.assertEqual(current['act_id'],act)
            self.assertEqual(keys[0][0],authority_key(current['observation']))
            self.assertEqual(assign_opening_act(self.connection,contest,proof)['association'],'replayed')
        self.assertEqual(assign_opening_act(self.connection,contests[1],proofs[0])['reason'],'contest_mismatch')
        changed = source.synthetic(serial,year=2025,day=12)
        self.assertEqual(assign_contest_identity(self.connection,changed)['reason'],'conflicting_opening_proof')
        self.assertEqual(assign_opening_act(self.connection,contests[1],changed)['reason'],'contest_identity_unassigned')
        self.assertEqual(self.rows(changed),[])

    def test_database_reserves_a_canonical_typed_act_per_assigned_contest(self):
        source = self.fixture.fixture
        serial = str(10_000_000+uuid4().int%80_000_000)
        raw,policy,stop = source.synthetic_document(serial)
        first,duplicate = [source.review(*source.admitted(raw,policy),((0,stop),)) for _ in range(2)]
        contest = assign_contest_identity(self.connection,first)['contest_id']
        self.assertEqual(assign_contest_identity(self.connection,duplicate)['contest_id'],contest)
        act = assign_opening_act(self.connection,contest,first)
        observation = act['observation']
        with self.assertRaises(UniqueViolation) as rejected,self.connection.transaction():
            self.connection.execute('''INSERT INTO public.dentro_iaia_act_identity
                (review_proof_id,act_id,canonical_proof_id,authority_key,observation,observation_digest)
                VALUES (%s,%s,%s,%s,%s,%s)''',(duplicate,uuid4(),duplicate,digest(uuid4().bytes),
                                             Jsonb(observation),digest(canonical(observation))))
        self.assertEqual(rejected.exception.diag.constraint_name,'dentro_iaia_opening_act_contest_anchor')
        self.assertEqual(self.rows(duplicate),[])
        self.assertEqual(assign_opening_act(self.connection,contest,duplicate)['act_id'],act['act_id'])

    def test_cross_contest_and_unassigned_proofs_append_nothing(self):
        _,contest,opening,role = self.proofs()
        number = str(10_000_000 + uuid4().int % 80_000_000)
        foreign_proof = self.fixture.fixture.synthetic(number)
        foreign = assign_contest_identity(self.connection,foreign_proof)['contest_id']
        self.assertNotEqual(contest,foreign)
        self.assertEqual(assign_opening_act(self.connection,foreign,opening)['reason'],'contest_mismatch')
        self.assertEqual(read_opening_act(self.connection,foreign,opening)['reason'],'contest_mismatch')
        self.fixture.assign(opening,role)
        self.assertEqual(with_current_opening_act(self.connection,foreign,opening,role,self.unexpected)['reason'],
                         'contest_mismatch')
        self.assertEqual(self.rows(opening),[])
        _,_,unassigned,_ = self.proofs(assigned=False)
        self.assertEqual(assign_opening_act(self.connection,contest,unassigned)['reason'],'contest_identity_unassigned')
        self.assertEqual(self.rows(unassigned),[])

    def unexpected(self,*args):
        self.fail('A pending or stale proof cannot run the transactional callback')

    def test_hook_requires_stored_act_stored_offering_and_exact_proof_tuple(self):
        route,contest,opening,role = self.proofs()
        self.assertEqual(with_current_opening_act(self.connection,contest,opening,role,self.unexpected)['reason'],
                         'offering_unassigned')
        offering = self.fixture.assign(opening,role)
        self.assertEqual(with_current_opening_act(self.connection,contest,opening,role,self.unexpected)['reason'],
                         'opening_act_unassigned')
        act = assign_opening_act(self.connection,contest,opening)
        _,_,other_opening,other_role = self.proofs()
        self.fixture.assign(other_opening,other_role)
        self.assertEqual(with_current_opening_act(self.connection,contest,opening,other_role,self.unexpected)['reason'],
                         'opening_and_offering_require_same_current_page')
        regime = self.fixture.fixture.review(*route,(offering_fixture._REGIME,))
        self.assertEqual(with_current_opening_act(self.connection,contest,opening,role,self.unexpected,regime_proof_id=regime)['reason'],
                         'regime_applicability_unproven')

        def inspect(connection,current,selected):
            self.assertEqual(connection.info.transaction_status,TransactionStatus.INTRANS)
            self.assertEqual(connection.execute('SHOW transaction_isolation').fetchone(),('read committed',))
            return current['act_id'],selected['offering_id']

        self.assertEqual(with_current_opening_act(self.connection,contest,opening,role,inspect),
                         (act['act_id'],offering['offering_id']))

    def test_failed_association_rolls_back_the_act_write(self):
        _,contest,opening,_ = self.proofs()

        def interrupt(query):
            if query.startswith('INSERT INTO public.dentro_iaia_opening_act'):
                raise ValueError('Synthetic association interruption after insert')

        with opening_fixture.ProbeConnection.observed(interrupt) as connection:
            with self.assertRaisesRegex(ValueError,'Synthetic association interruption'):
                assign_opening_act(connection,contest,opening)
        self.assertEqual(self.rows(opening),[])
        self.assertEqual(assign_opening_act(self.connection,contest,opening)['status'],'assigned')

    def test_c2_requalification_keeps_act_id_historical_proof_and_current_alias(self):
        original = json.loads(offering_fixture._POLICY.read_bytes())
        original['relationship']['publisher_key'] = 'e3-opening-probe-'+uuid4().hex
        replacement = deepcopy(original)
        replacement['relationship']['act_scope'] += ' (verified repeat)'
        _,first,_ = self.fixture.proofs(policy=original)
        contest = read_contest_identity(self.connection,first)['contest_id']
        initial = assign_opening_act(self.connection,contest,first)
        _,second,_ = self.fixture.proofs(policy=replacement)
        with self.assertRaisesRegex(ValueError,'Direct C2 qualification is superseded'):
            read_opening_act(self.connection,contest,first)
        next_act = assign_opening_act(self.connection,contest,second)
        self.assertEqual((next_act['act_id'],next_act['association']),(initial['act_id'],'same_scope'))
        self.assertEqual(self.rows(first),self.rows(second))
        self.assertNotEqual(next_act['observation']['qualification_id'],initial['observation']['qualification_id'])

    def test_review_source_and_native_policy_retirement_during_preparation_prevent_any_write(self):
        for target in ('review','source','policy'):
            with self.subTest(target=target):
                (source,_),contest,opening,_ = self.proofs()
                revision, = self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()
                pending = True

                def withdraw_before_fence(query):
                    nonlocal pending
                    if pending and query.startswith("SELECT s.inputs->'direct'"):
                        pending = False
                        with connect() as other:
                            if target=='review':
                                withdraw_scope(other,opening,opening_fixture.ACTOR,'Isolated opening review withdrawal')
                            elif target=='source':
                                revoke(other,source,'exact-page',1,'Isolated opening route withdrawal')
                            else:
                                advance_policy(other,revision,'Isolated opening policy withdrawal')

                with opening_fixture.ProbeConnection.observed(withdraw_before_fence) as connection:
                    with self.assertRaises(StaleWork):
                        assign_opening_act(connection,contest,opening)
                self.assertEqual(self.rows(opening),[])
                with self.assertRaises(StaleWork):
                    assign_opening_act(self.connection,contest,opening)

    def test_hook_callback_failure_rolls_back_sql_under_the_current_fence(self):
        _,contest,opening,role = self.proofs()
        self.fixture.assign(opening,role)
        act = assign_opening_act(self.connection,contest,opening)
        query = 'SELECT created_at FROM public.dentro_iaia_opening_act WHERE opening_proof_id=%s'
        parameters = (opening,)
        before = self.connection.execute(query,parameters).fetchone()

        def abort(connection,current,offering):
            self.assertEqual(current['act_id'],act['act_id'])
            connection.execute('''UPDATE public.dentro_iaia_opening_act SET created_at=created_at+interval '1 hour'
                WHERE opening_proof_id=%s''',parameters)
            self.assertNotEqual(connection.execute(query,parameters).fetchone(),before)
            raise ValueError('Isolated callback aborted')

        with self.assertRaisesRegex(ValueError,'Isolated callback aborted'):
            with_current_opening_act(self.connection,contest,opening,role,abort)
        self.assertEqual(self.connection.execute(query,parameters).fetchone(),before)

    def test_hook_holds_offering_review_lock_through_its_transaction(self):
        _,contest,opening,role = self.proofs()
        self.fixture.assign(opening,role)
        opened = assign_opening_act(self.connection,contest,opening)
        started,proceed,writer_started = (Event() for _ in range(3))
        pids = {}

        def apply(connection,act,offering):
            pids['hook'] = connection.info.backend_pid
            started.set()
            self.assertTrue(proceed.wait(8))
            act_id, = connection.execute('''SELECT act_id FROM public.dentro_iaia_opening_act
                WHERE opening_proof_id=%s FOR SHARE''',(act['review_proof_id'],)).fetchone()
            return str(act_id)

        def hook():
            with connect() as connection:
                return with_current_opening_act(connection,contest,opening,role,apply)

        def withdraw():
            with connect() as connection:
                pids['withdraw'] = connection.info.backend_pid
                writer_started.set()
                return withdraw_scope(connection,role,opening_fixture.ACTOR,'Isolated offering review withdrawal')

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcome = pool.submit(hook)
            try:
                self.assertTrue(started.wait(8))
                writer = pool.submit(withdraw)
                self.assertTrue(writer_started.wait(8))
                deadline,blockers = monotonic()+5,[]
                while monotonic() < deadline and pids['hook'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['withdraw'],)).fetchone()
                    proceed.wait(0.01)
                self.assertIn(pids['hook'],blockers)
            finally:
                proceed.set()
            self.assertEqual(outcome.result(timeout=8),opened['act_id'])
            self.assertTrue(writer.result(timeout=8)['withdrawn'])
        with self.assertRaises(StaleWork):
            with_current_opening_act(self.connection,contest,opening,role,self.unexpected)
        self.assertEqual(read_opening_act(self.connection,contest,opening)['status'],'assigned')
