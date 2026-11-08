import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_employment_facts import apply_document_frameworks, extract_employment_frameworks
from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_resource_handoffs import materialize_resource
from test_ingestion_facts import FactsAssertions
from test_ingestion_gazette import edition_pdf
from test_ingestion_projection import ProjectionAssertions
import test_ingestion_contracts as contracts


HEADER = 'Edital 01/2026.\nEstabelece as normas para a realizacao de concurso publico.'


class EmploymentFrameworkTest(unittest.TestCase):
    def document(self, clause, page=1, unit='whole'):
        text = HEADER + '\n\n' + clause
        return {'url': 'https://official.example.org/notice.pdf', 'sha256': 'a' * 64, 'unit_key': unit,
                'pages': [{'page': page, 'text': text, 'validation': {'accepted': True}}]}

    def fact(self, clause, **changes):
        document = self.document(clause)
        return {'digest': document['sha256'], 'unit_key': 'whole', 'opening_notice': True,
                'employment_frameworks': extract_employment_frameworks(document), **changes}

    def role(self, regime=None, digest='a' * 64, unit='whole'):
        proof = {'sha256': digest, 'unit_key': unit, 'page': 2, 'passage': 'Cargo: Analista de Informática'}
        return {'id': 'it', 'regime': regime, 'evidence': {'title': [proof], 'is_it': [proof],
                'regime': [] if regime is None else [proof], 'workplaces': []}}

    def test_operative_opening_order_can_govern_by_the_federal_servant_statute(self):
        proposals = extract_employment_frameworks(self.document(
            'CONSIDERANDO o disposto nas Leis nº 8.112, de 11 de dezembro de 1990; torna pública '
            'a abertura de concurso público destinado ao provimento dos cargos permanentes.'))
        self.assertEqual([proposal['regime'] for proposal in proposals], ['statutory'])
        self.assertEqual(extract_employment_frameworks(self.document(
            'Bibliografia: Lei nº 8.112, de 11 de dezembro de 1990.')), [])

    def test_general_opening_clause_supplies_its_later_table_regime_with_a_citation(self):
        fact = self.fact('Todos os empregos publicos deste concurso serao regidos pela CLT.')
        role, = apply_document_frameworks([self.role()], [fact])
        self.assertEqual(role['regime'], 'clt')
        self.assertEqual(role['evidence']['regime'][0]['page'], 1)
        self.assertIn('regidos pela CLT', role['evidence']['regime'][0]['passage'])
        self.assertEqual(role['evidence']['regime'][0]['scope'], 'all_document_vacancies')

    def test_normative_opening_can_name_the_full_labor_code(self):
        proposals = extract_employment_frameworks(self.document(
            'O concurso publico destina-se a admissao de candidatos para preenchimento de vagas, sob o regime da Consolidacao das Leis do Trabalho - CLT.'))
        self.assertEqual([proposal['regime'] for proposal in proposals], ['clt'])

    def test_an_explicit_statutory_legal_framework_is_recognized(self):
        proposals = extract_employment_frameworks(self.document(
            'Os servidores nomeados estarao sujeitos ao regime juridico estatutario.'))
        self.assertEqual([proposal['regime'] for proposal in proposals], ['statutory'])

    def test_global_and_role_specific_conflicts_remain_unknown(self):
        fact = self.fact('Os servidores nomeados serao submetidos ao regime estatutario.')
        role, = apply_document_frameworks([self.role('clt')], [fact])
        self.assertIsNone(role['regime'])
        self.assertEqual(len(role['evidence']['regime']), 2)

    def test_a_global_clause_does_not_hide_conflicting_role_proposals(self):
        fact = self.fact('Todos os cargos estao sujeitos ao regime estatutario.', roles=[self.role('statutory'), self.role('clt')])
        role, = apply_document_frameworks([self.role()], [fact])
        self.assertIsNone(role['regime'])
        self.assertTrue(role['regime_conflict'])
        fact['roles'] = [{**self.role(), 'regime_conflict': True}]
        self.assertIsNone(apply_document_frameworks([self.role('statutory')], [fact])[0]['regime'])

    def test_a_following_role_section_does_not_become_part_of_the_general_clause(self):
        fact = self.fact('Todos os cargos estao sujeitos ao regime estatutario.\n'
                         'Cargo: Analista de informatica\nRegime celetista.')
        self.assertEqual([framework['regime'] for framework in fact['employment_frameworks']], ['statutory'])
        self.assertNotIn('Cargo:', fact['employment_frameworks'][0]['evidence'][0]['passage'])

    def test_a_different_pdf_or_act_cannot_lend_its_regime(self):
        fact = self.fact('Todos os cargos estao sujeitos ao regime estatutario.')
        for role in (self.role(digest='b' * 64), self.role(unit='other-act')):
            self.assertIsNone(apply_document_frameworks([role], [fact])[0]['regime'])

    def test_nonopening_later_and_unaccepted_pages_cannot_supply_a_framework(self):
        clause = 'Todos os cargos estao sujeitos ao regime estatutario.'
        self.assertEqual(extract_employment_frameworks(self.document(clause, page=2)), [])
        document = self.document(clause)
        document['pages'][0]['text'] = 'Resultado do concurso.\n' + clause
        self.assertEqual(extract_employment_frameworks(document), [])
        document['pages'][0]['validation']['accepted'] = False
        with self.assertRaises(ValueError):
            extract_employment_frameworks(document)

    def test_role_limited_conditional_negative_and_syllabus_clauses_cannot_be_global(self):
        for clause in ('Apenas os candidatos aprovados para o cargo de Analista serao regidos pela CLT.',
                       'Os candidatos aprovados poderao ser submetidos ao regime celetista.',
                       'Os empregados admitidos nao serao regidos pela CLT.',
                       'Conteudo programatico\nOs servidores nomeados estao sujeitos ao regime estatutario.'):
            self.assertEqual(extract_employment_frameworks(self.document(clause)), [])

    def test_an_isolated_act_uses_its_owned_first_page_not_the_gazettes_first_page(self):
        document = self.document('Todos os cargos estao sujeitos ao regime estatutario.', page=7, unit='act-one')
        document['owned_first_page'] = 7
        proposals = extract_employment_frameworks(document)
        self.assertEqual([proposal['regime'] for proposal in proposals], ['statutory'])
        self.assertEqual(proposals[0]['evidence'][0]['unit_key'], 'act-one')


class EmploymentPipelineAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    pending = FactsAssertions.pending
    workspace = FactsAssertions.workspace
    project = ProjectionAssertions.project

    def test_opening_page_regime_and_later_vacancies_publish_without_reextracting(self):
        _, job = self.pending()
        body = edition_pdf([['Edital 01/2026.', 'Estabelece as normas para a realizacao de concurso publico.',
            'Todos os cargos estao sujeitos ao regime estatutario.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'],
            ['Quadro de cargos e vagas', 'Cargo: Analista de informatica', 'Local de trabalho: AA.']])
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        while stage := self.queue.claim(['ingestion_reconcile']):
            reconcile_pdf(self.repo, stage)
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        while fact := self.queue.claim(['ingestion_facts']):
            extract_page_facts(self.repo, fact)
        current = self.project()
        self.assertEqual(current['catalog_decision']['stage'], 'registration_open')
        role, = current['facts']['roles']
        self.assertEqual(role['regime'], 'statutory')
        self.assertEqual(role['evidence']['regime'][0]['page'], 1)
        self.assertEqual(role['evidence']['title'][0]['page'], 2)
        with self.repo.connection() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), association)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            packets = [json.loads(row[0]) for row in db.execute('SELECT payload FROM ingestion_page_facts ORDER BY page')]
        self.assertEqual(packets[1]['roles'][0]['regime'], None)


class EmploymentPipelineSqliteTest(EmploymentPipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class EmploymentPipelinePostgresTest(EmploymentPipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
