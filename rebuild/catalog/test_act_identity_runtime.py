"""Test exact current-source act identity with isolated PostgreSQL and retained official bytes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from uuid import UUID, uuid4

import psycopg

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import advance_policy, enroll, StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import canonical, digest
from rebuild.listings.direct_authority import ADAPTER
from rebuild.listings.routes import register, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.publishers.publisher import extract_page, portuguese_date, qualify
from rebuild.repair.test_native_copy import direct_native_run
from rebuild.repair.test_scan_runtime import native_run
from rebuild.repair.test_vision_review_runtime import _pdf
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_identity_store import assign_act_identity, read_act_identity
from rebuild.catalog.act_scope import register_scope, withdraw_scope
from rebuild.catalog.test_act_evidence_runtime import FIXTURES, ROOT


DOCUMENT = ROOT/'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace/dou-2025-07-31-section-3-page-212.pdf'
POLICY = ROOT/'rebuild/publishers/tribunal_policy.json'
ACTOR = 'test-independent-reviewer'
WORD_RANGES = ((219,312),(361,373))


class RevokeAtAuthorityRead(psycopg.Connection):
    """Withdraw one synthetic route at the first qualifying SQL context read."""

    def execute(self, query, *args, **kwargs):
        result = super().execute(query, *args, **kwargs)
        if self.source is not None and str(query).startswith("SELECT s.inputs->'direct'"):
            with connect() as other:
                revoke(other,self.source,'exact-page',1,'Synthetic withdrawal between preparation and write')
            self.source = None
        return result


class DurableActIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client = connect(),storage()
        apply(cls.connection,'iaia',load_migrations(ROOT/'rebuild/migrations/iaia'))
        cls.raw = DOCUMENT.read_bytes()
        cls.text = extract_page(cls.raw)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def official_checkpoint(self, raw, *, institution=None, policy=None):
        if policy is None:
            policy = json.loads(POLICY.read_bytes())
        if institution is not None:
            policy['institution'] = institution
        policy['relationship']['publisher_key'] = 'e1-identity-test-'+uuid4().hex
        reader = policy['reader']
        reader['page_digest'] = digest(raw)
        text = self.text if raw.startswith(self.raw) else extract_page(raw)
        qid = qualify(self.connection,policy,raw,text)['qualification_id']
        inputs = {'adapter':ADAPTER,'revision':1,'pages':[reader['source_url']],
                  'direct':{'qualification_id':qid,'policy':policy}}
        source = 'e1-identity-test-'+uuid4().hex
        authority = {'authority_url':policy['relationship']['publisher_url'],'scope':'Isolated exact retained publisher page',
                     'link_text':'Isolated exact retained publisher page','effective_from':reader['publication_date'],
                     'effective_until':reader['publication_date'],'adapter':ADAPTER}
        register(self.connection,source,'exact-page',authority,inputs)

        def transport(url, allowed, deadline, *, max_bytes):
            self.assertEqual((url,allowed),(reader['source_url'],[reader['source_url']]))
            return {'requested_url':url,'url':url,'hops':[{'url':url,'status':200}],
                    'content_type':'application/pdf','sha256':digest(raw),'raw':raw,
                    'retrieved_at':datetime.now(timezone.utc).isoformat()}

        run(self.connection,source,'exact-page',inputs,route_generation=1,fetcher=transport)
        version = eligible(self.connection,source,'exact-page',1)[0]
        promote(self.connection,self.client,source,'exact-page',*version)
        return source, self.checkpoint(source,version,raw)

    def checkpoint(self, source, version, raw):
        run_id = enroll(self.connection,self.client,source,'exact-page',*version,digest(raw))['run_id']
        self.assertEqual(work_one(self.connection,self.client,run_id,page=1)['status'],'checkpointed')
        return run_id

    def review(self, source, run_id, ranges=WORD_RANGES):
        origin, = self.connection.execute('SELECT origin_id FROM public.dentro_iaia_public_document_origin WHERE source_key=%s',
                                          (source,)).fetchone()
        snapshot = read_native_window(self.connection,run_id,origin,limit=1)
        page = snapshot['pages'][0]
        reference = {key:page[key] for key in ('page','candidate_id','decision_id','decision_digest')}
        review = {'version':1,'receipt_binding':snapshot['source']['receipt_binding'],'fragments':[
            {**reference,'part':0,'start':start,'stop':stop} for start,stop in ranges]}
        chosen = register_scope(self.connection,run_id,origin,review,ACTOR,'Exact reviewed original coordinates for isolated proof')
        self.assertEqual(chosen['status'],'verified')
        return chosen['proof_id']

    def altered_copy(self):
        return self.raw+b'\n% synthetic same-endpoint replacement '+uuid4().hex.encode()+b'\n'

    def separate_issue(self, number, publication_day, *, trailing=False):
        # Both C2 routes and issued bodies in this test are synthetic, with literal dated headers outside the act.
        policy = json.loads(POLICY.read_bytes())
        reader, relationship = policy['reader'],policy['relationship']
        issuer = reader['issuing_authority']
        title = f'EDITAL Nº {number}'
        heading = f'{title}, DE 30 DE JULHO DE 2025'
        body = [heading,'1º CONCURSO PÚBLICO PARA SERVIDORES',f'O PRESIDENTE DO {issuer}',
                'torna público que o resultado final no concurso público para cadastro',
                'dos quadros de pessoal da Justiça Federal fica devidamente homologado',
                'nesta data pelo Presidente do TRF da 6ª Região.',
                'DES. FEDERAL ANA DA COSTA','Presidente do TRF da 6ª Região']
        appendix = ['TRIBUNAL REGIONAL ELEITORAL'] if trailing else []
        day = publication_day.isoformat()
        url = f'https://pesquisa.in.gov.br/isolated-e1-identity/{uuid4().hex}?data={publication_day:%d%%2F%m%%2F%Y}&pagina=1'
        issue = f'Nº 9001, {portuguese_date(publication_day)}'
        reader.update(act_identifier=title,act_date='2025-07-30',publication_date=day,page=1,source_url=url,
                      required_text=[heading,issuer],publication_assertion=issue)
        relationship.update(effective_from=day,effective_until=day,
                            authority_evidence={'source_urls':[url],'basis':'Synthetic separate publication fixture only'})
        raw = _pdf(body+appendix+['Seção 3',issue])
        first,last = sum(len(line.split()) for line in body[:-2]),sum(len(line.split()) for line in body)
        return self.official_checkpoint(raw,policy=policy), first, last, last+sum(len(line.split()) for line in appendix)

    def cli(self, *args):
        result = subprocess.run([sys.executable,'-m','rebuild.catalog.act_identity_cli',*args],
                                capture_output=True,text=True,timeout=45)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def anchor_count(self, observation):
        identity = observation['identity']
        key = digest(canonical([identity['issuer_id'],identity['kind'],identity['number']]))
        return self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_act_identity
            WHERE authority_key=%s AND review_proof_id=canonical_proof_id''',(key,)).fetchone()[0]

    def test_a_concurrent_publishers_share_one_opaque_act_and_replay_via_cli(self):
        proofs = [self.review(*self.official_checkpoint(self.raw)) for _ in range(2)]
        barrier = threading.Barrier(2)

        def publish(proof):
            with connect() as connection:
                barrier.wait(5)
                return assign_act_identity(connection,proof)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish,proofs))
        self.assertTrue(all(item['status']=='assigned' for item in results))
        self.assertEqual(len({item['act_id'] for item in results}),1)
        self.assertEqual(UUID(results[0]['act_id']).version,4)
        self.assertEqual(self.anchor_count(results[0]['observation']),1)
        assignment = self.cli('assign','--proof',proofs[0])
        self.assertEqual(assignment['association'],'replayed')
        self.assertEqual(self.cli('read','--proof',proofs[0])['act_id'],assignment['act_id'])
        evidence = assignment['observation']['identity']
        self.assertEqual(evidence['subject'],'dos quadros de pessoal da Justiça Federal de 1º e 2º Graus da 6ª Região')
        self.assertEqual(evidence['edition_reference'],{'kind':'scoped_ordinal','literal':'1º CONCURSO PÚBLICO'})
        self.assertNotIn('01/2025',json.dumps(evidence,ensure_ascii=False))
        self.assertEqual(assignment['contest_linkage'],'pending')

    def test_b_same_official_endpoint_with_changed_bytes_stays_pending(self):
        original = self.review(*self.official_checkpoint(self.raw))
        first = assign_act_identity(self.connection,original)
        self.assertEqual(first['status'],'assigned')
        replacement = self.review(*self.official_checkpoint(self.altered_copy()))
        held = assign_act_identity(self.connection,replacement)
        self.assertEqual((held['status'],held['reason']),('pending','changed_body_same_publication'))
        self.assertEqual(read_act_identity(self.connection,replacement)['reason'],'act_identity_unassigned')

    def test_c_unknown_authority_and_other_act_kinds_remain_pending(self):
        source,run_id,_ = native_run(self.connection,self.client,self.raw)
        handoff = self.review(source,run_id)
        self.assertEqual(assign_act_identity(self.connection,handoff)['reason'],'unsupported_source_authority')
        raw = (FIXTURES/'dou_20260601_s3_p162.pdf').read_bytes()
        source,run_id,_ = direct_native_run(self.connection,self.client,raw,extract_page(raw))
        reclassification = self.review(source,run_id,((992,1170),))
        self.assertEqual(assign_act_identity(self.connection,reclassification)['reason'],'unsupported_scoped_identity')

    def test_d_source_withdrawal_after_preparation_prevents_assignment(self):
        source,run_id = self.official_checkpoint(self.raw)
        proof = self.review(source,run_id)
        with RevokeAtAuthorityRead.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as retiring:
            retiring.source = source
            with self.assertRaises(StaleWork):
                assign_act_identity(retiring,proof)
        affected = self.connection.execute('SELECT 1 FROM public.dentro_iaia_act_identity WHERE review_proof_id=%s',(proof,)).fetchone()
        self.assertIsNone(affected)

    def test_e_directory_member_cannot_supply_the_identity_of_a_different_issuer(self):
        trf4 = json.loads((FIXTURES/'dou_20260601_s3_p162.c2-policy.json').read_bytes())['institution']
        proof = self.review(*self.official_checkpoint(self.raw,institution=trf4))
        held = assign_act_identity(self.connection,proof)
        self.assertEqual((held['status'],held['reason']),('pending','unsupported_scoped_identity'))
        self.assertIsNone(held['act_id'])

    def test_f_bad_first_scope_cannot_allocate_and_complete_scope_can(self):
        number = f'9{uuid4().int%100000000:08d}'
        checkpoint, before_signature, complete, trailing = self.separate_issue(number,date(2025,7,31),trailing=True)
        for stop in (before_signature,complete-1,trailing):
            proof = self.review(*checkpoint,((0,stop),))
            result = assign_act_identity(self.connection,proof)
            self.assertEqual((result['status'],result['reason']),('pending','unsupported_scoped_identity'))
            row = self.connection.execute('SELECT 1 FROM public.dentro_iaia_act_identity WHERE review_proof_id=%s',(proof,)).fetchone()
            self.assertIsNone(row)
            withdraw_scope(self.connection,proof,ACTOR,'Supersede incomplete synthetic review')
        proof = self.review(*checkpoint,((0,complete),))
        first = assign_act_identity(self.connection,proof)
        self.assertEqual((first['association'],self.anchor_count(first['observation'])),('new',1))
        mirror, _, mirror_end, _ = self.separate_issue(number,date(2025,8,1))
        second = assign_act_identity(self.connection,self.review(*mirror,((0,mirror_end),)))
        self.assertEqual((second['association'],second['act_id']),('mirror',first['act_id']))

    def test_z_same_scope_requalification_preserves_id_and_requires_current_mirror(self):
        source,run_id = self.official_checkpoint(self.raw)
        proof = self.review(source,run_id)
        first = assign_act_identity(self.connection,proof)
        revision, = self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()
        advance_policy(self.connection,revision,'Synthetic review authority rotation')
        with self.assertRaises(StaleWork):
            read_act_identity(self.connection,proof)
        mirror = self.review(*self.official_checkpoint(self.altered_copy()))
        self.assertEqual(assign_act_identity(self.connection,mirror)['reason'],'changed_body_same_publication')
        version = eligible(self.connection,source,'exact-page',1)[0]
        requalified = self.review(source,self.checkpoint(source,version,self.raw))
        state = assign_act_identity(self.connection,requalified)
        self.assertEqual((state['act_id'],state['association']),(first['act_id'],'same_scope'))
        self.assertEqual(assign_act_identity(self.connection,mirror)['reason'],'changed_body_same_publication')
