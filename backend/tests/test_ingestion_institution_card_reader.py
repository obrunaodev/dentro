"""Replay public official and renamed synthetic card layouts without live requests."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_institution_listing import acquire_institution_listing
from app.ingestion_admission import admission_decision
from collectors.protocols import parse_html
from collectors.http_cache import _ResponseBody
from app.ingestion_institution_listing import InstitutionNamespaceViolation
from app.ingestion_listing import request_listing
from app.ingestion_routes import set_route
from app.collection import configured_targets
from app.research_workflow import request_research
from app.worker import process_job
from test_ingestion_institution_acquisition import InstitutionAcquisitionAssertions
import test_ingestion_contracts as contracts

FIXTURES = Path(__file__).parent / 'fixtures'
ROOT = 'https://portal.concursos.ifmg.edu.br/edital'
DETAIL = ROOT + '/ver/168'


class InstitutionalCardReaderTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': self.folder.name,
                                     'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        env.start()
        self.addCleanup(env.stop)
        self.policy = {'max_pages': 3, 'request_timeout_seconds': 5}
        self.entry = {'id': 'official-fixture', 'kind': 'institution', 'url': ROOT,
            'label': 'INSTITUTO FEDERAL DE MINAS GERAIS', 'jurisdiction': 'federal', 'branch': 'executive',
            'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}

    def test_official_cards_acquire_generic_reader_and_retain_distinct_selections(self):
        body = (FIXTURES / 'ifmg-2026-official-directory.html').read_bytes()
        detail = (FIXTURES / 'ifmg-2026-official-contest.html').read_bytes()
        result = {'pages': [{'url': ROOT}]}
        def fetch(url, **options):
            self.assertEqual(url, DETAIL)
            return detail
        self.assertTrue(acquire_institution_listing(self.entry, body, self.policy, result, fetch), result)
        definition = self.entry['proposed_definition']
        rows, metadata = parse_html(body, definition, ROOT)
        self.assertEqual(len(rows), 177)
        ordinary = next(row for row in rows if '1077/2026' in row['title'])
        self.assertEqual(ordinary['url'], DETAIL)
        self.assertEqual(ordinary['institution'], 'INSTITUTO FEDERAL DE MINAS GERAIS')
        self.assertIsNone(ordinary['original_published_at'])
        self.assertIsNone(ordinary['published_at'])
        self.assertFalse(result['listing_receipt']['complete'])
        sample = result['listing_acquisition']['detail_sample']
        self.assertEqual(sample['url'], DETAIL)
        self.assertEqual(sample['opening_date_observations'][0]['date'], '2026-10-07')
        self.assertEqual(sample['opening_date_observations'][0]['meaning'], 'document_list_date_not_verified_original')
        self.assertEqual(metadata['exhaustion'], 'unknown')
        for marker, expected in [('Professor Substituto - 1175/2026', 'temporary_selection'),
                                 ('Estágio Não Obrigatório - 1112/2026', 'internship_selection'),
                                 ('Bolsista Atendimento Educacional Especializado - 108/2025', 'scholarship_selection')]:
            row = next(row for row in rows if marker in row['title'])
            decision = admission_decision({'record': row, 'definition': definition})
            self.assertEqual(decision, {'action': 'exclude', 'reason': expected})
        self.assertEqual(admission_decision({'record': ordinary, 'definition': definition})['action'], 'admit')

    def test_renamed_layout_supports_multiple_links_and_explicit_dates(self):
        root = 'https://example.org/portal'
        entry = {**self.entry, 'url': root, 'label': 'Fundação Aurora'}
        body = b'''<html><div class="shared-shell"><h1>Concursos e processos seletivos</h1>
          <nav><a href="/portal/other">Concursos antigos</a></nav><section class="selection-area">
          <div class="tile-unit"><h2 class="case-title">Concurso P\xc3\xbablico - Edital 09/2026</h2>
          <p class="agency-label">Funda\xc3\xa7\xc3\xa3o Aurora</p><time itemprop="datePublished" datetime="2026-10-04">04/10</time>
          <a class="aux-file" href="/portal/file.pdf">Anexo</a><a class="open-entry" href="/portal/contest/9">Ver detalhes</a></div>
          <div class="tile-unit"><h2 class="case-title">Processo seletivo Est\xc3\xa1gio - 08/2026</h2>
          <p class="agency-label">Funda\xc3\xa7\xc3\xa3o Aurora</p><a class="aux-file" href="/portal/other.pdf">Anexo</a>
          <a class="open-entry" href="/portal/contest/8">Mais detalhes</a></div>
          </section></div></html>'''
        detail = b'''<html><div class="shared-shell"><h1>Concurso P\xc3\xbablico - Edital 09/2026</h1>
          <p>Funda\xc3\xa7\xc3\xa3o Aurora</p><a href="/portal/opening.pdf">Edital</a></div></html>'''
        result = {'pages': [{'url': root}]}
        def fetch(url, **options):
            self.assertEqual(url, root + '/contest/9')
            self.assertEqual(options['permission'], {'roots': [root], 'exact': []})
            return detail
        self.assertTrue(acquire_institution_listing(entry, body, self.policy, result, fetch), result)
        rows, _ = parse_html(body, entry['proposed_definition'], root)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['url'], root + '/contest/9')
        self.assertEqual(rows[0]['published_at'], '2026-10-04')
        self.assertIsNone(rows[0]['original_published_at'])
        self.assertIsNone(rows[1]['published_at'])
        self.assertEqual(admission_decision({'record': rows[1], 'definition': entry['proposed_definition']})['reason'], 'internship_selection')

    def test_redirected_navigation_retains_requested_and_final_urls(self):
        root = 'https://example.org/portal'
        requested = root + '/concursos'
        final = requested + '/'
        entry = {**self.entry, 'url': root, 'label': 'Fundação Aurora'}
        initial = b'<html><main><h1>Instituicao</h1><a href="/portal/concursos">Concursos</a></main></html>'
        listing = b'''<html><div class="shared-shell"><h1>Concursos publicos</h1><section class="area">
          <div class="card"><h2 class="case-title">Concurso Publico - Edital 09/2026</h2>
          <p class="agency-label">Fundacao Aurora</p><a class="aux-file" href="/portal/file.pdf">Anexo</a><a class="open-entry" href="/portal/contest/9">Ver detalhes</a></div>
          <div class="card"><h2 class="case-title">Processo seletivo Estagio - 08/2026</h2>
          <p class="agency-label">Fundacao Aurora</p><a class="aux-file" href="/portal/other.pdf">Anexo</a><a class="open-entry" href="/portal/contest/10">Mais detalhes</a></div>
          </section></div></html>'''
        redirected = _ResponseBody(listing, {'url': requested, 'final_url': final, 'status': 200})
        detail = b'<html><div class="shared-shell"><h1>Concurso Publico - Edital 09/2026</h1><p>Fundacao Aurora</p><a href="/portal/opening.pdf">Edital</a></div></html>'
        result = {'pages': [{'url': root}]}
        def fetch(url, **kwargs):
            return {requested: redirected, root + '/contest/9': detail}[url]
        self.assertTrue(acquire_institution_listing(entry, initial, self.policy, result, fetch), result)
        receipt = result['listing_receipt']['pages'][0]
        self.assertEqual(receipt['requested_url'], requested)
        self.assertEqual(receipt['url'], final)
        self.assertEqual(receipt['http_evidence']['url'], requested)

    def test_archived_listing_preserves_http_charset_evidence(self):
        root = 'https://example.org/portal'
        entry = {**self.entry, 'url': root, 'label': 'Fundação Aurora'}
        html = '''<div class="shell"><h1>Concursos e processos seletivos</h1><section class="area">
          <div class="card"><h2>Concurso Público - Edital 09/2026</h2><p>Fundação Aurora</p>
          <a href="/portal/contest/9">Ver detalhes</a></div>
          <div class="card"><h2>Processo seletivo Estágio - 08/2026</h2><p>Fundação Aurora</p>
          <a href="/portal/contest/8">Ver detalhes</a></div></section></div>'''.encode('windows-1252')
        body = _ResponseBody(html, {'url': root, 'final_url': root, 'status': 200,
                              'content_type': 'text/html; charset=windows-1252',
                              'sha256': hashlib.sha256(html).hexdigest()})
        detail = '''<div class="shell"><h1>Concurso Público - Edital 09/2026</h1>
          <p>Fundação Aurora</p><a href="/portal/opening.pdf">Edital</a></div>'''.encode('utf-8')
        result = {'pages': [{'url': root}]}
        self.assertTrue(acquire_institution_listing(entry, body, self.policy, result,
                         lambda *args, **kwargs: detail), result)
        self.assertEqual(result['listing_receipt']['pages'][0]['http_evidence']['content_type'],
                         'text/html; charset=windows-1252')

    def test_single_page_budget_does_not_fetch_a_detail(self):
        body = (FIXTURES / 'ifmg-2026-official-directory.html').read_bytes()
        result = {'pages': [{'url': ROOT}]}
        self.assertFalse(acquire_institution_listing(self.entry, body, {**self.policy, 'max_pages': 1}, result,
                         lambda *args, **kwargs: self.fail('Sample budget exceeded')))
        self.assertEqual(result['listing_acquisition']['reason'], 'institution_card_sample_budget_exhausted')

    def test_external_detail_redirect_is_rejected(self):
        body = (FIXTURES / 'ifmg-2026-official-directory.html').read_bytes()
        detail = (FIXTURES / 'ifmg-2026-official-contest.html').read_bytes()
        redirected = _ResponseBody(detail, {'url': DETAIL, 'final_url': 'https://elsewhere.example.org/foreign', 'status': 200})
        with self.assertRaises(InstitutionNamespaceViolation):
            acquire_institution_listing(self.entry, body, self.policy, {'pages': [{'url': ROOT}]},
                                        lambda *args, **kwargs: redirected)
        self.assertNotIn('proposed_definition', self.entry)

    def test_generic_selection_is_not_automatically_classified_as_temporary(self):
        definition = {'config': {}, 'role': 'institution'}
        record = {'title': 'Processo seletivo de pessoal', 'excerpt': '', 'record_type': 'contest_candidate'}
        self.assertEqual(admission_decision({'record': record, 'definition': definition}),
                         {'action': 'inspect', 'reason': 'specific_concurso_evidence_missing'})

    def test_unconfirmed_names_do_not_authorize_a_broader_namespace(self):
        body = (FIXTURES / 'ifmg-2026-official-directory.html').read_bytes()
        foreign = body.replace(b'https://portal.concursos.ifmg.edu.br/edital/ver/168', b'https://portal.concursos.ifmg.edu.br/sibling/168')
        result = {'pages': [{'url': ROOT}]}
        self.assertFalse(acquire_institution_listing(self.entry, foreign, self.policy, result,
                         lambda *args, **kwargs: self.fail('Do not fetch untrusted links')))
        self.assertNotIn('proposed_definition', self.entry)


class CardIntegrationAssertions:
    prepare = InstitutionAcquisitionAssertions.prepare
    record = InstitutionAcquisitionAssertions.record
    setUp = InstitutionAcquisitionAssertions.setUp
    run_job = InstitutionAcquisitionAssertions.run_job
    select = InstitutionAcquisitionAssertions.select
    enumerate = InstitutionAcquisitionAssertions.enumerate
    discover_unknown_institution = InstitutionAcquisitionAssertions.discover_unknown_institution
    validate_pages = InstitutionAcquisitionAssertions.validate_pages

    def test_directory_validation_to_listing_and_separate_dispositions(self):
        body = (FIXTURES / 'ifmg-2026-official-directory.html').read_bytes()
        detail = (FIXTURES / 'ifmg-2026-official-contest.html').read_bytes()
        candidate = self.discover_unknown_institution(ROOT, 'INSTITUTO FEDERAL DE MINAS GERAIS')
        acquired, requests = self.validate_pages(candidate, {ROOT: body, DETAIL: detail})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready', acquired['protocol_validation'])
        self.assertEqual([url for url, _ in requests], [ROOT, DETAIL])
        self.assertEqual(acquired['definition']['path_prefix'], '/edital')
        self.assertFalse(acquired['protocol_validation']['listing_receipt']['complete'])
        self.assertNotIn('filters', acquired['definition']['config'])
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        source, = [item for item in configured_targets(self.repo, self.owner) if item['registry_id'] == candidate]
        set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason': 'isolated official card fixture'})
        request_listing(self.repo, source['id'], source)
        with patch('collectors.sources.fetch', return_value=body):
            outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_listing']), self.snapshot)
        self.assertIn(outcome, ('idle', 'blocked', 'ready'))
        with self.repo.connection() as db:
            rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (source['id'],))]
        self.assertEqual(len(rows), 177)
        for marker, expected in [('1077/2026', 'admitted'), ('Professor Substituto - 1175/2026', 'exclude'),
                                 ('Estágio Não Obrigatório - 1112/2026', 'exclude')]:
            row = next(item for item in rows if marker in item['title'])
            key = 'admission:' + source['id'] + ':' + row['record_key']
            queued = self.queue.get(key)
            self.assertIsNotNone(queued)
            self.queue.promote(key, queued['payload'])
            job = self.queue.claim(['ingestion_admission'])
            self.assertEqual(job['job_key'], key)
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), expected)
        with self.repo.connection() as db:
            ordinary = next(json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (source['id'],))
                            if '1077/2026' in row['payload'])
        self.assertEqual(ordinary['url'], DETAIL)
        self.assertIsNone(ordinary['original_published_at'])


class CardIntegrationSqliteTest(CardIntegrationAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CardIntegrationPostgresTest(CardIntegrationAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
