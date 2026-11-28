"""Exercise exact contest opening identity with retained bytes and PostgreSQL writer fences."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event
from time import monotonic
import unittest
from uuid import UUID, uuid4

import psycopg

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import advance_policy, enroll, StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest
from rebuild.listings.direct_authority import ADAPTER
from rebuild.listings.routes import register, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.publishers.publisher import extract_page, portuguese_date, qualify
from rebuild.repair.test_vision_review_runtime import _pdf
from rebuild.catalog import test_act_identity_runtime as homologation
from rebuild.catalog.act_identity_store import read_act_identity
from rebuild.catalog.contest_identity_store import assign_contest_identity, read_contest_identity
from rebuild.catalog.act_scope import read_scope, register_scope, withdraw_scope


ROOT = homologation.ROOT
CAPTURE = ROOT/'docs/verification/dentro-rebuild/evidence/c41-event-route'
POLICY = Path(__file__).with_name('trf6_opening_policy.json')
OPENING = (910,1094)
ACTOR = homologation.ACTOR


class ProbeConnection(psycopg.Connection):
    """Pause SQL at explicit I/O boundaries while real PostgreSQL locks are held."""

    def execute(self, query, *args, **kwargs):
        result = super().execute(query,*args,**kwargs)
        self.after_query(str(query))
        return result

    @classmethod
    def observed(cls, after_query):
        connection = cls.connect(os.environ['DATABASE_DSN'],autocommit=True,
                                 password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip())
        connection.after_query = after_query
        return connection


class ContestIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client = connect(),storage()
        apply(cls.connection,'iaia',load_migrations(ROOT/'rebuild/migrations/iaia'))
        cls.raw = (CAPTURE/'diary-opening.bin').read_bytes()
        cls.receipt = json.loads((CAPTURE/'manifest.json').read_bytes())['documents']['diary-opening']
        cls.text = extract_page(cls.raw)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    review = homologation.DurableActIdentityTests.review
    checkpoint = homologation.DurableActIdentityTests.checkpoint

    def admitted(self, raw=None, policy=None):
        saved = raw is None
        raw = self.raw if saved else raw
        policy = json.loads(POLICY.read_bytes()) if policy is None else policy
        reader = policy['reader']
        qid = qualify(self.connection,policy,raw,self.text if saved else extract_page(raw))['qualification_id']
        inputs = {'adapter':ADAPTER,'revision':1,'pages':[reader['source_url']],
                  'direct':{'qualification_id':qid,'policy':policy}}
        source = 'e1-contest-'+uuid4().hex
        authority = {'authority_url':policy['relationship']['publisher_url'],'scope':'Exact opening declaration',
                     'link_text':'Exact opening declaration','effective_from':reader['publication_date'],
                     'effective_until':reader['publication_date'],'adapter':ADAPTER}
        register(self.connection,source,'exact-page',authority,inputs)

        def transport(url, allowed, deadline, *, max_bytes):
            self.assertEqual((url,allowed),(reader['source_url'],[reader['source_url']]))
            if saved:
                return {**self.receipt,'raw':raw}
            return {'requested_url':url,'url':url,'hops':[{'url':url,'status':200}],
                    'content_type':'application/pdf','sha256':digest(raw),'raw':raw,
                    'retrieved_at':datetime.now(timezone.utc).isoformat()}

        run(self.connection,source,'exact-page',inputs,route_generation=1,fetcher=transport)
        version = eligible(self.connection,source,'exact-page',1)[0]
        promote(self.connection,self.client,source,'exact-page',*version)
        return source,self.checkpoint(source,version,raw)

    def synthetic(self, number, *, stop_offset=0, **details):
        raw,policy,stop = self.synthetic_document(number,**details)
        source,run_id = self.admitted(raw,policy)
        return self.review(source,run_id,((0,stop+stop_offset),))

    def synthetic_document(self, number, *, day=10, year=2024, published_on=None, subject='Analista Judiciário',
                           ordinal='1º', body=None, region='6ª'):
        policy = json.loads(POLICY.read_bytes())
        reader,relationship = policy['reader'],policy['relationship']
        issuer = reader['issuing_authority']
        signed = date(year,10,day)
        published = signed+timedelta(days=1) if published_on is None else date.fromisoformat(published_on)
        act = f'EDITAL Nº {number} - TRF DA {region} REGIÃO'
        heading = f'{act}, DE {portuguese_date(signed)}'
        title = f'{ordinal} CONCURSO PÚBLICO PARA A FORMAÇÃO DE CADASTRO DE RESERVA EM CARGOS DE {subject.upper()}'
        if body is None:
            body = [f'O PRESIDENTE DO {issuer}, tendo em vista a Lei Federal nº 1,',
                    f'torna pública a realização de concurso público para a formação de cadastro de reserva nos cargos de {subject}',
                    'dos quadros de pessoal da Justiça Federal, mediante as condições estabelecidas neste edital.']
        lines = [heading,title,*body]
        marker = f'Nº 198, {portuguese_date(published).lower()}'
        raw = _pdf([*lines,issuer,marker,'Seção 3'])
        publication = published.isoformat()
        url = f'https://pesquisa.in.gov.br/isolated-e1-opening/{uuid4().hex}?data={published:%d%%2F%m%%2F%Y}&pagina=1'
        reader.update(act_identifier=act,act_date=signed.isoformat(),publication_date=publication,
                      page=1,page_digest=digest(raw),source_url=url,required_text=[heading,issuer],
                      publication_assertion=marker)
        relationship.update(publisher_key='e1-contest-fixture-'+uuid4().hex,effective_from=publication,
                            effective_until=publication,authority_evidence={'source_urls':[url],'basis':'Synthetic test fixture'})
        return raw,policy,sum(len(line.split()) for line in lines)

    def rows(self, proofs):
        return self.connection.execute('''SELECT review_proof_id,contest_id,observation,anchor_proof_id
            FROM public.dentro_iaia_contest_opening WHERE review_proof_id=ANY(%s::char(64)[])
            ORDER BY review_proof_id''',(proofs,)).fetchall()

    def test_actual_concurrent_registration_retains_two_proofs_and_one_stable_uuid(self):
        proofs = [self.review(*self.admitted(),(OPENING,)) for _ in range(2)]
        self.assertEqual(read_contest_identity(self.connection,proofs[0])['reason'],'contest_identity_unassigned')
        barrier = Barrier(2)

        def assign(proof):
            with connect() as connection:
                barrier.wait(8)
                return assign_contest_identity(connection,proof)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(assign,proofs))
        contest_ids = {item['contest_id'] for item in results}
        self.assertEqual(len(contest_ids),1)
        contest_id = contest_ids.pop()
        self.assertEqual(UUID(contest_id).version,4)
        rows = self.rows(proofs)
        self.assertEqual({row[0] for row in rows},set(proofs))
        self.assertEqual({str(row[1]) for row in rows},{contest_id})
        self.assertEqual(len({row[3] for row in rows}),1)
        self.assertEqual(len({row[2]['source']['origin_id'] for row in rows}),2)
        self.assertEqual(len({row[2]['source']['receipt_binding'] for row in rows}),2)
        replay = read_contest_identity(self.connection,proofs[0])
        evidence = replay['observation']
        self.assertEqual((replay['association'],replay['contest_id']),('replayed',contest_id))
        self.assertEqual(evidence['issuer'],{'kind':'institution','institution_id':json.loads(POLICY.read_bytes())['institution']['institution_id'],
                                            'name':'Tribunal Regional Federal da 6ª Região'})
        self.assertEqual(evidence['opening'],{'identifier':'EDITAL Nº 1 - TRF DA 6ª REGIÃO','number':'1','act_date':'2024-10-10'})
        self.assertEqual(evidence['subject'],{'ordinal':'1º','roles':'Analista Judiciário e de Técnico Judiciário',
                                            'staff_scope':'dos quadros de pessoal da Justiça Federal de 1º e 2º Graus da 6ª Região'})
        self.assertEqual(evidence['evidence_scope'],'opening_declaration')
        self.assertFalse(replay['fact_approval'])
        cli = subprocess.run([sys.executable,'-m','rebuild.catalog.contest_identity_cli','assign','--proof',proofs[0]],
                             capture_output=True,text=True,timeout=45)
        self.assertEqual(cli.returncode,0,cli.stderr)
        self.assertEqual(json.loads(cli.stdout),replay)
        self.assertEqual(read_act_identity(self.connection,proofs[0])['contest_linkage'],'pending')

    def test_conflicting_date_subject_or_body_cannot_attach_to_existing_edition(self):
        number = str(10_000_000 + uuid4().int % 80_000_000)
        first = self.synthetic(number)
        self.assertEqual(assign_contest_identity(self.connection,first)['status'],'assigned')
        altered = [self.synthetic(number,day=12),self.synthetic(number,subject='Técnico Judiciário'),
                   self.synthetic(number),self.synthetic(number,ordinal='2º')]
        for proof in altered:
            with self.subTest(proof=proof):
                self.assertEqual(assign_contest_identity(self.connection,proof)['reason'],'conflicting_opening_proof')
        self.assertEqual(self.rows(altered),[])

    def test_competing_review_keeps_opening_association_pending(self):
        source,run_id = self.admitted()
        proof_id = self.review(source,run_id,(OPENING,))
        proof = read_scope(self.connection,proof_id)['proof']
        source_proof = proof['source']
        competing = register_scope(self.connection,run_id,source_proof['origin_id'],
            {'version':1,'receipt_binding':source_proof['receipt_binding'],
             'fragments':[{**proof['fragments'][0],'stop':OPENING[1]-1}]},ACTOR,'Synthetic overlapping range')
        try:
            self.assertEqual(competing['status'],'contested')
            self.assertEqual(assign_contest_identity(self.connection,proof_id)['reason'],'reviewed_scope_unavailable')
            self.assertEqual(self.rows([proof_id]),[])
        finally:
            withdraw_scope(self.connection,competing['proof_id'],ACTOR,'Isolated removal of the overlapping range')
        self.assertEqual(assign_contest_identity(self.connection,proof_id)['status'],'assigned')

    def test_homologation_ordinal_and_foreign_opening_reference_stay_pending(self):
        raw = homologation.DOCUMENT.read_bytes()
        policy = json.loads(homologation.POLICY.read_bytes())
        source,run_id = self.admitted(raw,policy)
        proof = self.review(source,run_id,homologation.WORD_RANGES)
        self.assertIn('01/2025',extract_page(raw))
        self.assertEqual(assign_contest_identity(self.connection,proof)['reason'],'unsupported_scoped_identity')
        self.assertEqual(self.rows([proof]),[])

    def test_authorization_and_inconsistent_numbering_are_not_openings(self):
        number = str(10_000_000 + uuid4().int % 80_000_000)
        issuer = json.loads(POLICY.read_bytes())['reader']['issuing_authority']
        candidates = [self.synthetic(number,body=[f'O PRESIDENTE DO {issuer} autoriza a realização de concurso público.']),
                      self.synthetic(number,region='4ª'),
                      self.synthetic(number+'/2025'),
                      self.synthetic(number,body=[f'O PRESIDENTE DO {issuer}, tendo em vista o EDITAL Nº 01/2025,',
                          'torna pública a realização de concurso público para a formação de cadastro de reserva nos cargos de Analista Judiciário',
                          'dos quadros de pessoal da Justiça Federal, mediante as condições estabelecidas neste edital.'])]
        for proof in candidates:
            self.assertEqual(assign_contest_identity(self.connection,proof)['reason'],'unsupported_scoped_identity')
        self.assertEqual(self.rows(candidates),[])

    def test_truncated_and_extended_declarations_stay_pending_before_allocation(self):
        number = str(10_000_000 + uuid4().int % 80_000_000)
        proofs = [self.synthetic(number,stop_offset=offset) for offset in (-1,1)]
        for proof in proofs:
            self.assertEqual(assign_contest_identity(self.connection,proof)['reason'],'unsupported_scoped_identity')
        self.assertEqual(self.rows(proofs),[])
        self.assertEqual(assign_contest_identity(self.connection,self.synthetic(number))['status'],'assigned')

    def test_withdrawn_proof_retains_history_and_current_requalification_keeps_uuid(self):
        source,run_id = self.admitted()
        proof = self.review(source,run_id,(OPENING,))
        original = assign_contest_identity(self.connection,proof)
        with connect() as connection:
            withdraw_scope(connection,proof,ACTOR,'Isolated removal of the assigned proof')
        with self.assertRaises(StaleWork):
            read_contest_identity(self.connection,proof)
        self.assertEqual(str(self.rows([proof])[0][1]),original['contest_id'])
        current = self.review(*self.admitted(),(OPENING,))
        replacement = assign_contest_identity(self.connection,current)
        self.assertEqual((replacement['association'],replacement['contest_id']),('same_scope',original['contest_id']))

    def test_source_withdrawal_blocks_inflight_and_following_assignment(self):
        self.check_withdrawal_race('UPDATE public.dentro_iaia_listing_route',
            lambda connection,source,proof:revoke(connection,source,'exact-page',1,'Isolated source withdrawal'))

    def test_native_policy_withdrawal_blocks_inflight_and_following_assignment(self):
        revision, = self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()
        self.check_withdrawal_race('INSERT INTO public.dentro_iaia_native_policy',
            lambda connection,source,proof:advance_policy(connection,revision,'Isolated native policy replacement'))

    def test_review_withdrawal_blocks_inflight_and_following_assignment(self):
        self.check_withdrawal_race('UPDATE public.dentro_iaia_act_scope',
            lambda connection,source,proof:withdraw_scope(connection,proof,ACTOR,'Isolated review withdrawal'))

    def test_publisher_policy_replacement_blocks_inflight_and_following_assignment(self):
        policy = json.loads(POLICY.read_bytes())
        policy['relationship']['publisher_key'] = 'e1-contest-policy-probe-'+uuid4().hex
        changed = deepcopy(policy)
        changed['relationship']['act_scope'] = 'Isolated replacement policy for this exact issue'
        self.check_withdrawal_race('INSERT INTO public.dentro_iaia_reader_qualification',
            lambda connection,source,proof:qualify(connection,changed,self.raw,self.text),
            policy=policy, error=ValueError, reason='Direct C2 qualification is superseded')

    def check_withdrawal_race(self, write_sql, withdraw, *, policy=None, error=StaleWork, reason=''):
        source,run_id = self.admitted(policy=policy)
        proof = self.review(source,run_id,(OPENING,))
        prepared,execute_fence,writer_holds,commit = (Event() for _ in range(4))
        pids = {}

        def after_prepare(query):
            if not prepared.is_set() and query.startswith("SELECT s.inputs->'direct'"):
                prepared.set()
                self.assertTrue(execute_fence.wait(8))

        def before_commit(query):
            if query.startswith(write_sql):
                writer_holds.set()
                self.assertTrue(commit.wait(8))

        def assign():
            with ProbeConnection.observed(after_prepare) as connection:
                pids['assign'] = connection.info.backend_pid
                return assign_contest_identity(connection,proof)

        def withdraw_first():
            with ProbeConnection.observed(before_commit) as connection:
                pids['withdraw'] = connection.info.backend_pid
                withdraw(connection,source,proof)

        with ThreadPoolExecutor(max_workers=2) as pool:
            assignment = pool.submit(assign)
            try:
                self.assertTrue(prepared.wait(8))
                withdrawal = pool.submit(withdraw_first)
                self.assertTrue(writer_holds.wait(8))
                execute_fence.set()
                deadline = monotonic()+5
                blockers = []
                while monotonic() < deadline and pids['withdraw'] not in blockers:
                    blockers, = self.connection.execute('SELECT pg_blocking_pids(%s)',(pids['assign'],)).fetchone()
                    commit.wait(0.01)
                self.assertIn(pids['withdraw'],blockers)
            finally:
                execute_fence.set()
                commit.set()
            withdrawal.result(timeout=8)
            with self.assertRaisesRegex(error,reason):
                assignment.result(timeout=8)
        with self.assertRaisesRegex(error,reason):
            assign_contest_identity(self.connection,proof)
        self.assertEqual(self.rows([proof]),[])
