"""Exercise immediate publication context rather than inheriting every page-wide edition reference."""
import base64
import gzip
import json
import os
from pathlib import Path
import unittest

from app.ingestion_container import edition_relationship, link_relationship
from app.ingestion_container_reuse import container_signature
from app.ingestion_inspection_cpu import inspect_page
import test_ingestion_contracts as contracts
from test_ingestion_container_reuse import ContainerReuseAssertions


class DocumentSectionTest(unittest.TestCase):
    def link(self, title='Acesse', section=None):
        return {'title': title, 'headings': ['Concursos Públicos: Edital 1/2022'] + ([] if section is None else [section]),
                'url': 'https://files.example.org/file.pdf', 'literal': '/file.pdf'}

    def test_immediate_document_sections_keep_the_explicit_edition(self):
        for section in ('Publicação oficial', 'Publicações de outubro', 'Edital consolidado',
                        'Documentos', 'Retificações', 'Provas e gabaritos', 'Resultados', 'Homologação'):
            with self.subTest(section=section):
                self.assertEqual(edition_relationship(self.link(section=section), '1/2022')[0], 'owned')

    def test_questions_faq_legal_and_salary_references_stay_unresolved(self):
        for title, section in [('Estadual (artigo 21)', 'Por que os critérios de prova variam?'),
                               ('Quadro Estrutura de Vencimentos', 'Os salários iniciais são iguais?'),
                               ('Constituição Estadual', None), ('Lei 123/2020', None), ('Decreto 123', None),
                               ('Acesse', 'Perguntas frequentes'), ('Acesse', 'Outras informações')]:
            with self.subTest(title=title, section=section):
                self.assertEqual(edition_relationship(self.link(title, section), '1/2022'),
                                 ('unresolved', 'document_section_relationship_unconfirmed'))

    def test_explicit_link_edition_remains_evidence_even_when_title_mentions_a_law(self):
        link = self.link('Edital 1/2022 - retificação conforme Lei 123', 'Dúvidas frequentes')
        self.assertEqual(edition_relationship(link, '1/2022')[0], 'owned')
        link['title'] = 'Edital 2/2022'
        self.assertEqual(edition_relationship(link, '1/2022'), ('unresolved', 'edition_relationship_unconfirmed'))

    def test_daily_journal_reference_requires_an_isolated_act_not_a_whole_pdf(self):
        for title, section in [('Diário do Legislativo - 20/10/2026', 'Publicações'),
                               ('Acesse', 'Diário Oficial'), ('Diário Oficial - Edital 1/2022', None)]:
            self.assertEqual(edition_relationship(self.link(title, section), '1/2022'),
                             ('unresolved', 'gazette_unit_relationship_unconfirmed'))

    def test_root_only_ordinary_document_relationship_and_other_contest_fence_remain(self):
        self.assertEqual(edition_relationship(self.link('Anexo I'), '1/2022')[0], 'owned')
        self.assertEqual(edition_relationship(self.link('Edital 1/2022', 'Outros concursos'), '1/2022')[0], 'unresolved')

    def test_original_archived_page_keeps_publications_but_not_faq_references(self):
        artifact = json.loads((Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-official-canary-preparation.json').read_text())
        body = gzip.decompress(base64.b64decode(artifact['embedded_archives']['almg_listing']['body']))
        result = inspect_page(body, artifact['almg']['observed_url'], {'html_tag': 'main'})
        pdfs = [(ordinal, link, link_relationship(link, '1/2022')) for ordinal, link in enumerate(result['links'])
                if link['url'].split('?')[0].lower().endswith('.pdf')]
        self.assertEqual(len(pdfs), 15)
        owned = [(ordinal, link) for ordinal, link, decision in pdfs if decision[0] == 'owned']
        unknown = [(ordinal, link) for ordinal, link, decision in pdfs if decision[0] == 'unresolved']
        self.assertEqual(len(owned), 1)
        self.assertEqual(len(unknown), 14)
        self.assertEqual(sum(decision[1] == 'gazette_unit_relationship_unconfirmed' for _, _, decision in pdfs), 12)
        self.assertTrue(any(link['headings'][-1].strip() == 'Edital consolidado' for _, link in owned))


class OwnershipPolicyAssertions:
    prepare = ContainerReuseAssertions.prepare
    record = ContainerReuseAssertions.record
    candidate = ContainerReuseAssertions.candidate
    run_inspection_fetch = ContainerReuseAssertions.run_inspection_fetch
    completed_container = ContainerReuseAssertions.completed_container
    drain = ContainerReuseAssertions.drain
    refresh = ContainerReuseAssertions.refresh

    def test_prior_policy_signature_does_not_reuse_completed_relationships(self):
        context = self.completed_container(17)
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.initial['workspace_id'],)).fetchone()[0])
            current_signature = container_signature(context, workspace)
            self.assertNotEqual(current_signature, 'prior-policy')
            db.execute("UPDATE ingestion_container_contexts SET fingerprint='prior-policy'")
        self.refresh(context, context['inspection']['links'])
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            latest = db.execute("SELECT context.fingerprint FROM ingestion_container_contexts context JOIN ingestion_container_scans scan ON scan.id=context.scan_id WHERE context.fingerprint=? AND scan.state='complete'", (current_signature,)).fetchone()[0]
        self.assertEqual(latest, current_signature)


class OwnershipPolicySqliteTest(OwnershipPolicyAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OwnershipPolicyPostgresTest(OwnershipPolicyAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
