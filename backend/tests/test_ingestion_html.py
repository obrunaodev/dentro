import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_fetch import request_fetch
from app.ingestion_html import scoped_html_projection
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.job_queue import Acknowledged
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class HtmlProjectionTest(unittest.TestCase):
    def projection(self, body):
        return scoped_html_projection(body.encode(), 'https://publisher.example.org/notice', {'html_tag': 'article'})

    def test_only_outside_body_chrome_is_ignored_and_inline_numbers_are_preserved(self):
        first = '<nav>Menu A</nav><article><header>Instituto Um — Edital 01/2026</header><p>Salário R$ <span>12.</span><span>345,67</span></p><footer>Publicado em 04/11/2026</footer></article>'
        projection = self.projection(first)
        self.assertEqual(projection, self.projection(first.replace('Menu A', 'Menu B')))
        self.assertIn('12.345,67', projection['text'])
        self.assertIn('Instituto Um', projection['text'])
        self.assertIn('04/11/2026', projection['text'])
        self.assertNotEqual(projection, self.projection(first.replace('04/11/2026', '05/11/2026')))

    def test_schedule_table_and_signed_link_order_change_the_semantic_input(self):
        body = '<article><h1>Concurso público</h1><table><tr><td>TI</td><td>5000</td></tr></table><p>Inscrições até 15/11/2026</p><a href="/file?sig=A&amp;sig=B&amp;x=1">Edital</a></article>'
        original = self.projection(body)
        self.assertEqual(original['links'][0]['url'], 'https://publisher.example.org/file?sig=A&sig=B&x=1')
        for changed in (body.replace('5000', '6000'), body.replace('15/11', '16/11'), body.replace('sig=A&amp;sig=B', 'sig=B&amp;sig=A')):
            self.assertNotEqual(original, self.projection(changed))

    def test_missing_ambiguous_or_empty_declared_body_cannot_become_unchanged(self):
        for body in ('<main>Wrong body</main>', '<article>One</article><article>Two</article>', '<article><script>Only code</script></article>'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.projection(body)
        self.assertIsNone(scoped_html_projection(b'<html>Unconfigured body</html>', 'https://publisher.example.org/notice', {}))


class HtmlConsumerAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job

    def pending(self):
        self.prepare()
        publisher = self.registry.get(self.source)
        publisher['definition']['config']['document'] = {'html_tag': 'article'}
        self.registry.revise(publisher, publisher['revision'], 'declared HTML document fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        record, = self.retain(self.record(document_url='https://publisher.example.org/journal/notice.html'))
        admit_record(self.repo, self.job(record))
        return self.queue.claim(['ingestion_fetch'])

    def extracted_html(self, body):
        job = self.pending()
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        return job

    def test_html_registration_is_retained_as_cited_facts_without_pdf_pages(self):
        from app.ingestion_facts import extract_page_facts
        self.extracted_html(b'<html><article><p>Ficam reabertas as inscricoes do concurso publico.</p><p>As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.</p></article></html>')
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_page_facts').fetchall()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)
        events = [event for row in rows for event in json.loads(row['payload'])['events']]
        self.assertEqual({event['type'] for event in events}, {'reopening', 'registration_opening', 'registration_deadline'})
        for event in events:
            proof, = event['evidence']
            self.assertNotIn('page', proof)
            self.assertEqual(proof['html_locator']['kind'], 'declared_html_text_range')

    def test_html_homologation_reaches_the_workspace_catalog_decision(self):
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        body = b'<article><p>Homologo o resultado final do concurso publico regido pelo Edital 01/2026.</p></article>'
        self.extracted_html(body)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = ProjectionAssertions.project(self)
        self.assertEqual(item['catalog_decision']['stage'], 'finalized')
        self.assertEqual(item['catalog_decision']['inclusion'], 'excluded')

    def test_foreign_html_homologation_cannot_finalize_the_current_edition(self):
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        body = b'<article><h1>EDITAL N.1/2026 - CONCURSO ATUAL</h1><p>HISTORICO: EDITAL N.99/2024</p><p>Fica homologado o resultado final do concurso publico do Edital n.99/2024.</p></article>'
        self.extracted_html(body)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = ProjectionAssertions.project(self)
        self.assertEqual(item['catalog_decision']['inclusion'], 'preliminary')
        self.assertTrue(all(event['scope'] == 'unresolved' for event in item['facts']['events']))

    def test_html_ordinal_without_year_does_not_inherit_the_current_edition_year(self):
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        self.extracted_html(b'<article><h1>EDITAL N.1/2026</h1><p>EDITAL N.99, DE 2 DE JANEIRO DE 2024</p><p>Homologo o resultado final do concurso publico.</p></article>')
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = ProjectionAssertions.project(self)
        self.assertEqual(item['catalog_decision']['inclusion'], 'preliminary')
        self.assertTrue(all(event['scope'] == 'unresolved' for event in item['facts']['events']))

    def test_html_role_heading_cannot_finalize_every_role(self):
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        body = b'<article><h2>Cargo: Analista de Sistemas</h2><p>Homologo o resultado final do concurso publico regido pelo Edital 01/2026.</p></article>'
        self.extracted_html(body)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = ProjectionAssertions.project(self)
        self.assertEqual(item['catalog_decision']['inclusion'], 'preliminary')
        self.assertTrue(all(event['scope'] == 'unresolved' for event in item['facts']['events']))

    def test_html_ranges_continue_without_repeating_completed_ranges(self):
        from app.ingestion_facts import extract_page_facts
        body = ('<article>' + '<p>' + 'x' * 31999 + '</p>' + ('<p>' + 'x' * 31999 + '</p>') * 8
                + '<p>Ficam reabertas as inscricoes do concurso publico.</p></article>').encode()
        self.extracted_html(body)
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 8)
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 10)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 0)

    def test_changed_html_input_cannot_commit_old_parsed_events(self):
        from app.ingestion_facts import _context, _pending_pages, _page_facts, _commit_page_facts
        from app.ingestion_fact_policy import fact_policy
        from app.ingestion_fact_context import fact_context
        from app.ingestion_resources import immutable_input
        body = b'<article><p>Ficam reabertas as inscricoes do concurso publico.</p></article>'
        job = self.extracted_html(body)
        held = self.queue.claim(['ingestion_facts'])
        policy = fact_policy(self.repo)
        with transaction(self.repo) as db:
            association, target = _context(db, held, held['payload']['association_id'])
            association = dict(association)
            document = immutable_input(db, association['resource_key'], target['semantic_generation'])['document']
            context = fact_context(db, association, target)
            pages = _pending_pages(db, self.repo, association, document, policy['version'], context['fingerprint'])
        facts = [_page_facts(document, page, policy['reference'], policy['states'], context['published_at'], 'whole') for page in pages]
        held['payload']['fact_context'] = context['fingerprint']
        request_fetch(self.repo, job['payload']['resource_key'], self.source, 1, force=True)
        with patch('app.ingestion_downloads.fetch', return_value=body.replace(b'Ficam reabertas', b'Nao ficam reabertas')):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        self.assertEqual(_commit_page_facts(self.repo, held, association, document, policy, context, pages, facts).outcome, 'facts_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 0)

    def test_raw_chrome_changes_do_not_repeat_reconciliation_but_content_changes_do(self):
        job = self.pending()
        body = b'<html><nav>Menu A</nav><article><h1>Concurso publico Edital 01/2026</h1><p>Inscricoes ate 15/11/2026.</p></article></html>'
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])), Acknowledged('succeeded'))
        from app.ingestion_workspace_text import owned_text_batch
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        content = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertTrue(content['document_complete'])
        self.assertIn('Inscricoes ate 15/11/2026', content['pages'][0]['text'])
        self.assertNotIn('Menu A', content['pages'][0]['text'])
        resource = job['payload']['resource_key']
        for content, expected in ((body.replace(b'Menu A', b'Menu B'), 1), (body.replace(b'15/11', b'16/11'), 2)):
            request_fetch(self.repo, resource, self.source, 1, force=True)
            with patch('app.ingestion_downloads.fetch', return_value=content):
                download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
            materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
            with self.repo.connection() as db:
                row = db.execute('SELECT desired_generation FROM contest_resources').fetchone()
                self.assertEqual(row['desired_generation'], expected)
            queued = self.queue.claim(['ingestion_reconcile'])
            if expected == 1:
                self.assertIsNone(queued)
            else:
                self.assertEqual(reconcile_pdf(self.repo, queued), Acknowledged('succeeded'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)

    def test_changed_semantic_policy_materializes_even_when_raw_bytes_do_not_change(self):
        job = self.pending()
        body = b'<html><article>Concurso publico Edital 01/2026 com informacoes oficiais.</article></html>'
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        resource = job['payload']['resource_key']
        request_fetch(self.repo, resource, self.source, 1, force=True)
        from app.ingestion_fetch import begin_fetch, complete_fetch
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        with self.repo.connection() as db:
            document = json.loads(db.execute('SELECT payload FROM resource_versions WHERE resource_key=? AND revision=1', (resource,)).fetchone()[0])
            projection = json.loads(db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=1', (resource,)).fetchone()[0])
        complete_fetch(self.repo, job, execution['id'], document, projection, policy_version=3)
        self.assertIsNotNone(job := self.queue.claim(['ingestion_materialize']))
        materialize_resource(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT desired_generation FROM contest_resources').fetchone()[0], 2)


class HtmlSqliteTest(HtmlConsumerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class HtmlPostgresTest(HtmlSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
