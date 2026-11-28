"""Exercise the official reference packet against retained evidence and isolated PostgreSQL."""

import unittest
from uuid import uuid4

from psycopg.pq import TransactionStatus

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.extraction.queue import StaleWork
from rebuild.listings.routes import current, recover, revoke
from rebuild.listings.runner import run
from rebuild.catalog import test_contest_identity_runtime as contest_fixture
from rebuild.catalog import test_offering_runtime as role_fixture
from rebuild.catalog import test_opening_act_runtime as opening_fixture
from rebuild.catalog.act_scope import withdraw_scope
from rebuild.catalog.contest_identity_store import assign_contest_identity
from rebuild.catalog.official_projection import with_official_reference
from rebuild.catalog.official_wire import VERSION, decode_envelope
from rebuild.catalog.opening_act_store import assign_opening_act
from rebuild.delivery.contract import ContractError, canonical, digest


class OfficialProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = opening_fixture.OpeningActRuntimeTests()
        cls.fixture.setUpClass()
        cls.connection = cls.fixture.connection
        cls.offerings = cls.fixture.fixture
        cls.retained = cls.offerings.fixture

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def register(self, *, with_regime=False):
        route,contest,opening,role = self.fixture.proofs()
        regime = self.retained.review(*route,(role_fixture._REGIME,)) if with_regime else None
        offering = self.offerings.assign(opening,role)
        act = assign_opening_act(self.connection,contest,opening)
        return route,(contest,opening,role),regime,act,offering

    def reference(self, proofs, *, revision=1, regime=None):
        return with_official_reference(self.connection,*proofs,lambda connection,payload:payload,
                                       revision=revision,regime_proof_id=regime)

    def unexpected(self,*args):
        self.fail('Evidence without current authority must not call the writer')

    def test_retained_trf6_packet_transfers_exact_receipt_dates_and_proofs(self):
        _,proofs,regime,act,offering = self.register(with_regime=True)
        self.assertEqual(self.reference(proofs,regime=regime)['reason'],'regime_applicability_unproven')
        payload = self.reference(proofs)
        manifest = self.retained.receipt
        source = payload['source']
        self.assertEqual(source['received_at'],manifest['retrieved_at'].replace('+00:00','Z'))
        self.assertEqual(payload['source_checked_at'],source['received_at'])
        self.assertEqual((source['source_url'],source['document_digest']),(manifest['url'],manifest['sha256']))
        provenance = act['observation']['source']
        self.assertEqual((source['origin_id'],source['receipt_binding']),(provenance['origin_id'],provenance['receipt_binding']))
        self.assertEqual(source['qualification_id'],act['observation']['qualification_id'])
        self.assertEqual((payload['contest_id'],payload['effective_scope']['act_id'],payload['effective_scope']['offering_id']),
                         (proofs[0],act['act_id'],offering['offering_id']))
        self.assertEqual((payload['opening']['signed_on'],source['published_on']),('2024-10-10','2024-10-11'))
        self.assertEqual(payload['opening']['act_date_evidence'],'printed_heading')
        self.assertEqual((source['section'],source['printed_page']),(3,149))
        for name,proof_id,bounds in (('opening',proofs[1],(910,1094)),('offering',proofs[2],(1472,1485))):
            with self.subTest(citation=name):
                proof = payload[name]['proof']
                self.assertEqual((proof['physical_page'],proof['start'],proof['stop']),(1,*bounds))
                stored, = self.connection.execute('SELECT proof FROM public.dentro_iaia_act_scope WHERE proof_id=%s',(proof_id,)).fetchone()
                for field in ('candidate_id','decision_id','decision_digest'):
                    self.assertEqual(proof[field],stored['fragments'][0][field])
                self.assertEqual(proof['review_proof_id'],proof_id)
        self.assertEqual(payload['offering']['specialty'],'Análise de Dados')
        self.assertEqual(payload['view'],{'tier':'historical_reference','lifecycle':'verification_pending','it_status':'unresolved',
                                         'territorial_match':'unresolved','workplace':None,'selection_eligible':False})
        message = {'schema_version':VERSION,'message_id':str(uuid4()),'kind':'catalog_revision','subject':'iaia-transfer',
                   'audience':'vps-transfer','stream':'iaia-events','sequence':1,'payload_digest':digest(payload),'payload':payload}
        self.assertEqual(decode_envelope(canonical(message))['payload'],payload)
        self.assertEqual(self.reference(proofs),payload)

    def test_reacquired_receipt_uses_current_instant_and_keeps_original_origin(self):
        (source,_),proofs,_,_,_ = self.register()
        before = self.reference(proofs)['source']
        generation,_,inputs = current(self.connection,source,'exact-page')
        revised = {**inputs,'revision':inputs['revision']+1}
        reader = inputs['direct']['policy']['reader']
        next_generation = recover(self.connection,source,'exact-page',generation,revised,reader['publication_date'])
        retained = self.retained
        fresh_stamp = '2026-11-17T02:31:48.104027+00:00'

        def fetch(url, allowed, deadline, *, max_bytes):
            self.assertEqual((url,allowed),(reader['source_url'],[reader['source_url']]))
            return {**retained.receipt,'retrieved_at':fresh_stamp,'raw':retained.raw}

        run(self.connection,source,'exact-page',revised,route_generation=next_generation,fetcher=fetch)
        version = eligible(self.connection,source,'exact-page',1)[0]
        self.assertEqual(promote(self.connection,retained.client,source,'exact-page',*version)['new_origins'],0)
        run_id = retained.checkpoint(source,version,retained.raw)
        opening = retained.review(source,run_id,(contest_fixture.OPENING,))
        role = retained.review(source,run_id,(role_fixture._ROLE,))
        contest = assign_contest_identity(self.connection,opening)['contest_id']
        self.offerings.assign(opening,role)
        assign_opening_act(self.connection,contest,opening)
        after = self.reference((contest,opening,role))
        self.assertEqual(after['source']['origin_id'],before['origin_id'])
        self.assertNotEqual(after['source']['receipt_binding'],before['receipt_binding'])
        self.assertEqual(after['source']['received_at'],fresh_stamp.replace('+00:00','Z'))
        self.assertEqual(after['source_checked_at'],after['source']['received_at'])
        first, = self.connection.execute('SELECT acquired_at FROM public.dentro_iaia_public_document_origin WHERE origin_id=%s',
                                         (before['origin_id'],)).fetchone()
        self.assertEqual(first.isoformat().replace('+00:00','Z'),before['received_at'])
        with self.assertRaises(StaleWork):
            with_official_reference(self.connection,*proofs,self.unexpected,revision=1)

    def test_uses_locked_revision_allocator_and_rejects_invalid_wire_before_writer(self):
        _,proofs,_,_,_ = self.register()
        callbacks = []

        def revision(connection):
            self.assertEqual(connection.info.transaction_status,TransactionStatus.INTRANS)
            callbacks.append('revision')
            return 3

        def write(connection,payload):
            self.assertEqual(connection.execute('SHOW transaction_isolation').fetchone(),('read committed',))
            callbacks.append('write')
            return payload

        payload = with_official_reference(self.connection,*proofs,write,revision=revision)
        self.assertEqual((payload['revision'],callbacks),(3,['revision','write']))
        with self.assertRaises(ContractError):
            with_official_reference(self.connection,*proofs,self.unexpected,revision=True)

    def test_mismatched_missing_and_withdrawn_authority_never_runs_writer(self):
        _,proofs,_,_,_ = self.register()
        contest,opening,role = proofs
        wrong = with_official_reference(self.connection,uuid4(),opening,role,self.unexpected,revision=self.unexpected)
        self.assertEqual(wrong['reason'],'contest_mismatch')
        _,other_contest,other_opening,other_role = self.fixture.proofs()
        self.assertEqual(other_contest,contest)
        self.assertEqual(with_official_reference(self.connection,*proofs[:2],other_role,self.unexpected,revision=1)['reason'],
                         'opening_and_offering_require_same_current_page')
        self.assertEqual(with_official_reference(self.connection,contest,other_opening,other_role,self.unexpected,revision=1)['reason'],
                         'offering_unassigned')
        with self.subTest(withdrawn='role'):
            withdraw_scope(self.connection,role,contest_fixture.ACTOR,'Isolated E3 reference review withdrawal')
            with self.assertRaises(StaleWork):
                with_official_reference(self.connection,*proofs,self.unexpected,revision=self.unexpected)
        with self.subTest(withdrawn='source'):
            (source,_),proofs,_,_,_ = self.register()
            revoke(self.connection,source,'exact-page',1,'Isolated E3 reference source withdrawal')
            with self.assertRaises(StaleWork):
                with_official_reference(self.connection,*proofs,self.unexpected,revision=self.unexpected)
