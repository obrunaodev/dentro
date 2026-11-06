"""Check publication chronology and partial versus global finalization through real ingestion."""
import os
import unittest

from app.catalog_projection import catalog_items
from test_ingestion_integrated_release import IntegratedReleaseSqliteTest
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class WorkflowAssertions:
    def test_ordered_publications_partial_and_global_homologation(self):
        source = self.select()
        opening = self.record('opening', '07/2026', published_at='2026-11-01',
                              document_url='https://files.example.org/opening.pdf')
        amendment = self.record('amendment', '07/2026', published_at='2026-11-02',
            title='Concurso público — Edital 07/2026 — Retificação', document_url='https://files.example.org/amendment.pdf')
        documents = {
            opening['document_url']: edition_pdf([[
                'Concurso publico. Instituto de Pesquisa. Edital 07/2026.',
                'Quadro de cargos e vagas.', 'Cargo: Analista de informatica',
                'Regime estatutario.', 'Local de trabalho: AA.',
                'Cargo: Tecnico administrativo', 'Regime estatutario.', 'Local de trabalho: AA.',
                'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']]),
            amendment['document_url']: edition_pdf([['Retificacao do Edital 07/2026.',
                'Permanecem inalteradas as demais disposicoes do edital.']]),
        }
        self.enumerate(source, [amendment, opening])
        self.process_pdfs(documents)
        self.publish(source)
        active, = catalog_items(self.repo)
        identity = active['id']
        library = self.main.catalog_documents(identity)['items']
        self.assertEqual([item['url'] for item in library], [opening['document_url'], amendment['document_url']])
        partial = self.record('partial', '07/2026', published_at='2026-11-03',
            title='Concurso público — Edital 07/2026 — Homologação parcial', document_url='https://files.example.org/partial.pdf')
        documents[partial['document_url']] = edition_pdf([[
            'Homologo o resultado final do concurso publico regido pelo Edital 07/2026 apenas para o cargo de Tecnico administrativo.']])
        self.enumerate(source, [partial, amendment, opening], token='2026-11-04T12:01:00+00:00')
        self.process_pdfs(documents)
        self.publish(source)
        self.assertEqual([item['id'] for item in catalog_items(self.repo)], [identity])
        original = documents[opening['document_url']]
        documents[opening['document_url']] = edition_pdf([[
            'Concurso publico. Instituto de Pesquisa. Edital 07/2026.', 'Quadro de cargos e vagas.',
            'Cargo: Analista de informatica', 'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])
        self.enumerate(source, [partial, amendment, opening], token='2026-11-04T12:01:20+00:00')
        self.process_pdfs(documents)
        self.publish(source)
        self.assertEqual(catalog_items(self.repo), [])
        self.assertEqual(len(self.main.discoveries(self.request)['items']), 1)
        documents[opening['document_url']] = original
        self.enumerate(source, [partial, amendment, opening], token='2026-11-04T12:01:40+00:00')
        self.process_pdfs(documents)
        self.publish(source)
        self.assertEqual([item['id'] for item in catalog_items(self.repo)], [identity])
        final = self.record('final', '07/2026', published_at='2026-11-04',
            title='Concurso público — Edital 07/2026 — Homologação', document_url='https://files.example.org/final.pdf')
        documents[final['document_url']] = edition_pdf([[
            'Homologo o resultado final do concurso publico regido pelo Edital 07/2026.']])
        self.enumerate(source, [final, partial, amendment, opening], token='2026-11-04T12:02:00+00:00')
        self.process_pdfs(documents)
        self.publish(source)
        retained, = catalog_items(self.repo)
        self.assertEqual(retained['id'], identity)
        self.assertEqual(retained['lifecycle']['decision']['reason'], 'finalized')
        self.assertEqual(self.main.catalog(self.request)['items'], [])
        self.assertEqual(self.main.discoveries(self.request)['items'], [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
        from app.ingestion_workspace_text import workspace_chat_documents
        retained = workspace_chat_documents(self.repo, identity)
        self.assertEqual([item['url'] for item in retained['documents']],
                         [opening['document_url'], amendment['document_url'], partial['document_url'], final['document_url']])


class WorkflowSqliteTest(WorkflowAssertions, IntegratedReleaseSqliteTest):
    pass


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class WorkflowPostgresTest(WorkflowAssertions, IntegratedReleaseSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
