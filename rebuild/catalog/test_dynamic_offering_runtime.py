"""Verify approved role derivation on a second native PDF and old immutable E2 evidence."""

import json
import unittest
from uuid import uuid4

from rebuild.extraction.queue import StaleWork
from rebuild.institutions.source import digest
from rebuild.listings.routes import revoke
from rebuild.listings.runner import connect
from rebuild.repair.test_vision_review_runtime import _pdf
from . import test_contest_identity_runtime as contest_fixture
from . import test_offering_runtime as offering_fixture
from .act_evidence import read_native_window
from .act_scope import withdraw_scope
from .contest_identity_store import assign_contest_identity
from .offering_store import assign_offering, read_offering


_ROLE = 'CARGO 37: TÉCNICO JUDICIÁRIO - ÁREA: APOIO TÉCNICO - ESPECIALIDADE: GESTÃO DE ARQUIVOS'
_SIBLING = 'CARGO 36: TÉCNICO JUDICIÁRIO - ÁREA: APOIO TÉCNICO - ESPECIALIDADE: GESTÃO DOCUMENTAL'
_FOLLOWING = 'CARGO 38: TÉCNICO JUDICIÁRIO - ÁREA: APOIO TÉCNICO - ESPECIALIDADE: CONTABILIDADE'
_LAW = 'Lei nº 8.112/1990'
_OPERATIVE = '1.7 Os servidores nomeados serão regidos pelo Regime Jurídico Único'
_REGIME = f'{_OPERATIVE} federal, nos termos da {_LAW}.'


class DynamicOfferingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.retained = contest_fixture.ContestIdentityTests()
        cls.retained.setUpClass()
        cls.connection = cls.retained.connection

    @classmethod
    def tearDownClass(cls):
        cls.retained.tearDownClass()

    def synthetic(self, *, extra=(), clause=(_REGIME,), before=(), body=(), closed=True, approved_role=_ROLE,
                  statute_approved=True, applicability_approved=True, detached=False):
        policy = json.loads(offering_fixture._POLICY.read_bytes())
        reader,relationship = policy['reader'],policy['relationship']
        issuer = reader['issuing_authority']
        number = str(10_000_000+uuid4().int%80_000_000)
        caption = f'EDITAL Nº {number} - TRF DA 6ª REGIÃO'
        opening = [f'{caption}, DE 4 DE SETEMBRO DE 2025',
                   '2º CONCURSO PÚBLICO PARA A FORMAÇÃO DE CADASTRO DE RESERVA EM CARGOS DE TÉCNICO JUDICIÁRIO',
                   f'O PRESIDENTE DO {issuer}, tendo em vista a Lei Federal nº 1,',
                   'torna pública a realização de concurso público para a formação de cadastro de reserva nos cargos de Técnico Judiciário',
                   'dos quadros de pessoal da Justiça Federal, mediante as condições estabelecidas neste edital.']
        marker = 'Nº 35, 5 de setembro de 2025'
        scope = ['1 DAS DISPOSIÇÕES PRELIMINARES',*clause,'1.8 As demais condições constam deste edital.',*before,
                 '2 DOS CARGOS',_SIBLING,'REQUISITO: Ensino superior.',*extra,_ROLE,'REQUISITO: Experiência comprovada.',*body]
        boundary = [_FOLLOWING,'REQUISITO: Formação superior.'] if closed else []
        lines = ['DIÁRIO OFICIAL DA UNIÃO',*opening,*scope,*boundary,'Seção 3',marker]
        raw = _pdf(lines)
        if detached:
            # Both fixture x coordinates have the same byte length, so the PDF xref remains valid.
            y = 750-25*lines.index(_ROLE)
            old,new = f'30 {y} Td (CARGO 37:'.encode(),f'99 {y} Td (CARGO 37:'.encode()
            self.assertEqual(raw.count(old),1)
            raw = raw.replace(old,new,1)
        url = f'https://pesquisa.in.gov.br/isolated-e2-dynamic/{uuid4().hex}?data=05%2F09%2F2025&pagina=1'
        approved_statute = [clause[0],_LAW] if statute_approved else [_OPERATIVE]
        if statute_approved and applicability_approved:
            approved_statute.append(' '.join(scope))
        reader.update(act_identifier=caption,act_date='2025-09-04',publication_date='2025-09-05',page=1,source_url=url,
                      required_text=[opening[0],issuer,approved_role,*approved_statute],publication_assertion=marker)
        reader['page_digest'] = digest(raw)
        relationship.update(publisher_key='e2-dynamic-test-'+uuid4().hex,effective_from='2025-09-05',effective_until='2025-09-05',
                            authority_evidence={'source_urls':[url],'basis':'Explicit isolated synthetic reader fixture'})
        source,run_id = self.retained.admitted(raw,policy)
        origin, = self.connection.execute('SELECT origin_id FROM public.dentro_iaia_public_document_origin WHERE source_key=%s',
                                          (source,)).fetchone()
        words = read_native_window(self.connection,run_id,origin,limit=1)['pages'][0]['words']
        route = source,run_id
        opening_proof = self.prove(route,words,' '.join(opening))
        self.assertEqual(assign_contest_identity(self.connection,opening_proof)['status'],'assigned')
        return route,words,opening_proof

    def prove(self, route, words, literal):
        wanted = literal.split()
        texts = [word['text'] for word in words]
        starts = [index for index,word in enumerate(texts) if word==wanted[0] and texts[index:index+len(wanted)]==wanted]
        self.assertEqual(len(starts),1,(literal,starts))
        start = starts[0]
        return self.retained.review(*route,((start,start+len(wanted)),))

    def regime_claims(self, role):
        rows = self.connection.execute('''SELECT regime_proof_id FROM public.dentro_iaia_offering
            WHERE role_proof_id=%s ORDER BY regime_proof_id NULLS FIRST''',(role,)).fetchall()
        return [claim for claim, in rows]

    def test_second_qualified_digest_role_offset_and_operative_statute_replay(self):
        route,words,opening = self.synthetic(before=('1.9 O cronograma será divulgado no portal.',),
                                             body=('JORNADA DE TRABALHO: 40 horas semanais.',))
        role = self.prove(route,words,_ROLE)
        regime = self.prove(route,words,_REGIME)
        self.assertNotEqual(next(word['order'] for word in words if word['text']=='37:'),1473)
        result = assign_offering(self.connection,opening,role,regime_proof_id=regime)
        self.assertEqual(result['status'],'assigned',result)
        observation = result['observation']
        self.assertEqual(observation['role']['designation'],{'code':37,'title':'Técnico Judiciário','area':'Apoio Técnico',
                                                              'specialty':'Gestão de Arquivos'})
        self.assertNotEqual(observation['role']['source']['document_digest'],self.retained.receipt['sha256'])
        self.assertEqual(observation['regime']['admission'],'concurso_estatutario')
        self.assertEqual(read_offering(self.connection,opening,role,regime_proof_id=regime),result)
        following = self.prove(route,words,_FOLLOWING)
        self.assertEqual(assign_offering(self.connection,opening,following)['reason'],'unsupported_scoped_identity')
        revoke(self.connection,route[0],'exact-page',1,'Isolated dynamic source withdrawal')
        with self.assertRaises(StaleWork):
            read_offering(self.connection,opening,role,regime_proof_id=regime)

    def test_sibling_and_even_a_policy_approved_truncated_heading_stay_pending(self):
        abbreviated = _ROLE.removesuffix(' DE ARQUIVOS')
        route,words,opening = self.synthetic(approved_role=abbreviated)
        sibling = self.prove(route,words,_SIBLING)
        self.assertEqual(assign_offering(self.connection,opening,sibling)['reason'],'unsupported_scoped_identity')
        truncated = self.prove(route,words,abbreviated)
        self.assertEqual(assign_offering(self.connection,opening,truncated)['reason'],'opening_block_unproven')
        withdraw_scope(self.connection,truncated,contest_fixture.ACTOR,'Isolated incomplete heading proof')
        full = self.prove(route,words,_ROLE)
        self.assertEqual(assign_offering(self.connection,opening,full)['reason'],'unsupported_scoped_identity')

    def test_intervening_act_issuer_or_detached_column_holds(self):
        options = ({'extra':('EDITAL Nº 92, DE 4 DE SETEMBRO DE 2025',)},
                   {'extra':('EXTRATO DE EDITAL Nº 92','AGÊNCIA INTERMUNICIPAL DO VALE')},
                   {'extra':('AGÊNCIA INTERMUNICIPAL DO VALE',)},
                   {'extra':('Agência Intermunicipal do Vale',)},
                   {'before':('1.9 O cronograma será divulgado no endereço eletrônico com as datas de cada prova',
                              'Agência Intermunicipal do Vale')},
                   {'extra':('TRIBUNAL REGIONAL FEDERAL DA 4ª REGIÃO',)},
                   {'detached':True})
        for option in options:
            with self.subTest(option=option):
                route,words,opening = self.synthetic(**option)
                role = self.prove(route,words,_ROLE)
                regime = self.prove(route,words,_REGIME)
                self.assertEqual(assign_offering(self.connection,opening,role)['reason'],'opening_block_unproven')
                self.assertEqual(assign_offering(self.connection,opening,role,regime_proof_id=regime)['reason'],
                                 'opening_block_unproven')
                self.assertEqual(self.regime_claims(role),[])

    def test_casual_law_exception_and_incomplete_operative_paragraph_hold(self):
        for clause,reason in (
            ((f'1.7 A {_LAW} foi citada no exame das inscrições.',),'unsupported_scoped_identity'),
            ((f'{_OPERATIVE} federal, salvo os casos da {_LAW}.',),'unsupported_scoped_identity'),
            ((_REGIME,'Exceto os candidatos aos cargos de nível superior.'),'opening_block_unproven'),
            ((_REGIME,'1.7.1 Exceto os candidatos aos cargos de nível superior.'),'regime_applicability_unproven'),
            ((_REGIME,'1.8 Ficam ressalvados os candidatos aos cargos de nível superior.'),'regime_applicability_unproven'),
        ):
            with self.subTest(clause=clause):
                route,words,opening = self.synthetic(clause=clause)
                role = self.prove(route,words,_ROLE)
                regime = self.prove(route,words,clause[0])
                self.assertEqual(assign_offering(self.connection,opening,role,regime_proof_id=regime)['reason'],reason)

    def test_later_exceptions_or_unqualified_continuation_hold_regime_only(self):
        for option in (
            {'before':('1.9 O disposto no item 1.7 não alcança o Cargo 37.',)},
            {'body':('2.3 Os nomeados para este cargo ficam excluídos da regra do item 1.7.',)},
            {'body':('ATRIBUIÇÕES: Ficam ressalvados os candidatos ao presente cargo.',)},
            {'closed':False},
            {'applicability_approved':False},
        ):
            with self.subTest(option=option):
                route,words,opening = self.synthetic(**option)
                role = self.prove(route,words,_ROLE)
                regime = self.prove(route,words,_REGIME)
                result = assign_offering(self.connection,opening,role,regime_proof_id=regime)
                self.assertEqual(result['reason'],'regime_applicability_unproven')
                self.assertEqual(self.regime_claims(role),[])
                assigned = assign_offering(self.connection,opening,role)
                self.assertEqual(assigned['status'],'assigned')
                self.assertIsNone(assigned['observation']['regime'])
                self.assertEqual(self.regime_claims(role),[None])
                self.assertEqual(read_offering(self.connection,opening,role,regime_proof_id=regime),result)

    def test_operative_law_must_be_explicitly_approved(self):
        route,words,opening = self.synthetic(statute_approved=False)
        role = self.prove(route,words,_ROLE)
        regime = self.prove(route,words,_REGIME)
        result = assign_offering(self.connection,opening,role,regime_proof_id=regime)
        self.assertEqual(result['reason'],'unsupported_scoped_identity')

    def test_federal_law_needs_current_federal_issuer_classification(self):
        route,words,opening = self.synthetic()
        role = self.prove(route,words,_ROLE)
        regime = self.prove(route,words,_REGIME)
        institution = json.loads(offering_fixture._POLICY.read_bytes())['institution']['institution_id']
        prior, = self.connection.execute('SELECT government_level FROM public.dentro_iaia_institution WHERE institution_id=%s',
                                          (institution,)).fetchone()
        self.assertEqual(prior,'federal')

        def classify(level):
            with connect() as registry,registry.transaction():
                registry.execute('SELECT pg_advisory_xact_lock(1313012)')
                registry.execute('UPDATE public.dentro_iaia_institution SET government_level=%s WHERE institution_id=%s',
                                 (level,institution))

        classify('state')
        try:
            result = assign_offering(self.connection,opening,role,regime_proof_id=regime)
            self.assertEqual(result['reason'],'federal_issuer_unverified')
            role_only = assign_offering(self.connection,opening,role)
            self.assertIsNone(role_only['observation']['regime'])
        finally:
            classify(prior)
        proved = assign_offering(self.connection,opening,role,regime_proof_id=regime)
        self.assertEqual(proved['offering_id'],role_only['offering_id'])
        self.assertEqual(proved['observation']['regime']['jurisdiction'],'federal')
