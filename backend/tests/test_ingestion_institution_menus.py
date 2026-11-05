"""Purpose-bound menu enumeration stays separate from document ownership and completeness."""
import copy
import json
import os
import re
import unittest
from unittest.mock import patch

from app.ingestion_listing import request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.research_workflow import request_research
from app.collection import configured_targets
from app.worker import process_job
from collectors.http_cache import _ResponseBody
from collectors.institution_menus import parse_menu_listing, validate_menu_reader
from collectors.protocols import parse_html
from collectors.registry import validate_source
from test_ingestion_institution_acquisition import InstitutionAcquisitionAssertions, SECOND
import test_ingestion_contracts as contracts

URL = 'https://new-institution.example.org/concursos'
MENU = b'''<html><header><nav role="navigation"><ul id="official-menu">
<li id="current"><a href="/concursos">Concursos em andamento</a><ul>
<li id="year"><a href="#">2026</a><ul>
<li id="teacher"><a href="/concursos/11">Concurso publico Edital 11/2026 - Professor de Quimica</a></li>
<li id="temporary"><a href="/concursos/12">Processo seletivo simplificado Edital 12/2026</a></li>
<li id="foreign"><a href="https://other.example.org/13">Concurso publico Edital 13/2026</a></li>
</ul></li></ul></li>
<li id="finished"><a href="/concursos/arquivo">Concursos finalizados</a><ul>
<li id="medical"><a href="/concursos/14">Concurso publico Edital 14/2024 - Medico</a></li>
</ul></li>
<li id="unrelated"><a href="https://social.example.org/">Rede social</a></li>
</ul></nav></header><main><h1>Noticias institucionais</h1><a href="https://youtube.com/">Video</a></main></html>'''


def source():
    return validate_source({'label': 'Generic institution menu', 'url': URL, 'adapter': 'html', 'role': 'institution',
        'jurisdiction': 'state', 'branch': 'executive',
        'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None},
        'allowed_hosts': ['new-institution.example.org'], 'path_prefix': '/concursos', 'config': {
            'record_reader': {'mode': 'institution_menu', 'root': {'tag': 'ul', 'id': 'official-menu'},
                'branches': [{'selector': {'tag': 'li', 'id': 'current'}, 'purpose_text': 'Concursos em andamento'},
                    {'selector': {'tag': 'li', 'id': 'finished'}, 'purpose_text': 'Concursos finalizados'}], 'id_attribute': 'id'}}})


class InstitutionMenuParserTest(unittest.TestCase):
    def test_menu_membership_policy_requires_exact_supported_integer(self):
        config = source()['config']['record_reader']
        validate_menu_reader(config)
        validate_menu_reader({**config, 'membership_policy': 1})
        for value in (True, False, '1', 0, 2, None):
            with self.assertRaises(ValueError):
                validate_menu_reader({**config, 'membership_policy': value})
        with self.assertRaises(ValueError):
            validate_menu_reader({**config, 'unexpected_policy': 1})

    def test_disjoint_branches_preserve_all_roles_native_identity_and_rejected_rows(self):
        rows, metadata = parse_html(MENU, source(), URL)
        candidates = [row for row in rows if row['record_type'] == 'contest_candidate']
        self.assertEqual({row['record_locator']['native_id'] for row in candidates}, {'teacher', 'temporary', 'medical'})
        self.assertTrue(all(row['institution'] is None and row['published_at'] is None
                            and row['original_published_at'] is None for row in rows))
        self.assertEqual(len(rows), 6)
        self.assertEqual(metadata['raw_rows'], 7)
        self.assertEqual(metadata['unresolved_rows'], 1)
        self.assertEqual(metadata['exhaustion'], 'unknown')
        self.assertIsNone(metadata['next_url'])
        self.assertFalse(metadata['menu_receipt']['institution_listing_complete'])
        rejected, = [row for row in metadata['menu_receipt']['rows'] if 'reason' in row]
        self.assertEqual((rejected['native_id'], rejected['reason']), ('foreign', 'out_of_namespace'))
        self.assertNotIn('youtube', repr(metadata))
        self.assertNotIn('Rede social', repr(rows))
        teacher, = [row for row in candidates if row['record_locator']['native_id'] == 'teacher']
        self.assertEqual(teacher['field_evidence']['menu_row']['ancestor_labels'], ['Concursos em andamento', '2026'])
        self.assertNotIn('Professor', next(row for row in rows if row['record_locator']['native_id'] == 'year')['title'])

    def test_numbered_concurso_leaf_is_candidate_without_expanding_faq_links(self):
        for label in ('Concurso 11/2026', 'Concursos 11/2026'):
            body = MENU.replace(b'Concurso publico Edital 11/2026 - Professor de Quimica', label.encode())
            rows, _ = parse_html(body, source(), URL)
            leaf = next(row for row in rows if row['record_locator']['native_id'] == 'teacher')
            self.assertEqual(leaf['record_type'], 'contest_candidate')
            self.assertIsNone(leaf['institution'])
        body = MENU.replace(b'Concurso publico Edital 11/2026 - Professor de Quimica', b'Perguntas sobre concursos 11/2026')
        rows, _ = parse_html(body, source(), URL)
        self.assertEqual(next(row for row in rows if row['record_locator']['native_id'] == 'teacher')['record_type'], 'navigation')

    def test_semantic_changes_preserve_record_identity_and_unknown_metadata(self):
        first, _ = parse_html(MENU, source(), URL)
        altered, _ = parse_html(MENU.replace(b'Professor de Quimica', b'Professor de Informatica'), source(), URL)
        before = next(row for row in first if row['record_locator']['native_id'] == 'teacher')
        after = next(row for row in altered if row['record_locator']['native_id'] == 'teacher')
        self.assertEqual(before['record_key'], after['record_key'])
        self.assertNotEqual(before['title'], after['title'])
        self.assertIsNone(after['institution'])

    def test_ambiguous_changed_missing_and_nested_scopes_fail_visibly(self):
        mutations = [MENU.replace(b'Concursos em andamento', b'Transparencia'),
            MENU.replace(b'id="teacher"', b'id="medical"'), MENU.replace(b'id="teacher"', b'data-old="teacher"'),
            MENU.replace(b'>2026</a>', b'>2026</a><a href="/concursos/outro">Outro</a>'),
            MENU.replace(b'<nav role="navigation">', b'<div>').replace(b'</nav>', b'</div>')]
        for body in mutations:
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_html(body, source(), URL)
        config = source()
        config['config']['record_reader']['branches'].append({'selector': {'tag': 'li', 'id': 'year'}, 'purpose_text': 'Concursos abertos'})
        with self.assertRaises(ValueError):
            parse_html(MENU.replace(b'>2026</a>', b'>Concursos abertos</a>'), config, URL)

    def test_explicit_mixed_selection_purpose_is_supported_without_faq_substring_match(self):
        config = source()
        config['config']['record_reader']['branches'][0]['purpose_text'] = 'Concursos e processos seletivos'
        body = MENU.replace(b'Concursos em andamento', b'Concursos e processos seletivos')
        rows, _ = parse_html(body, config, URL)
        self.assertTrue(any('Processo seletivo' in row['title'] for row in rows))
        config['config']['record_reader']['branches'][0]['purpose_text'] = 'FAQ sobre concursos'
        with self.assertRaises(ValueError):
            parse_html(body, config, URL)

    def test_mode_is_opt_in_and_cannot_mix_article_reader_fields(self):
        config = source()['config']['record_reader']
        for field, value in (('record', {'tag': 'li'}), ('fields', {}), ('end', {'tag': 'li'}), ('self_link', True)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_menu_reader({**config, field: value})
        body = MENU.replace(b'<li id="unrelated">', b'<li id="teacher">')
        # Native uniqueness is within selected branches; unrelated site navigation is outside the claim.
        self.assertEqual(parse_html(body, source(), URL)[1]['raw_rows'], 7)


class MenuWorkerAssertions:
    setUp = InstitutionAcquisitionAssertions.setUp
    prepare = InstitutionAcquisitionAssertions.prepare
    record = InstitutionAcquisitionAssertions.record
    run_job = InstitutionAcquisitionAssertions.run_job
    select = InstitutionAcquisitionAssertions.select
    enumerate = InstitutionAcquisitionAssertions.enumerate
    discover_unknown_institution = InstitutionAcquisitionAssertions.discover_unknown_institution
    validate_pages = InstitutionAcquisitionAssertions.validate_pages
    enumerate_acquired = InstitutionAcquisitionAssertions.enumerate_acquired

    def test_unknown_institution_menu_validation_listing_and_admission_keep_coverage_incomplete(self):
        candidate = self.discover_unknown_institution()
        acquired, requests = self.validate_pages(candidate, {URL: MENU})
        self.assertEqual([url for url, _ in requests], [URL])
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(acquired['definition']['config']['record_reader']['mode'], 'institution_menu')
        self.assertFalse(acquired['protocol_validation']['listing_receipt']['complete'])
        target, calls = self.enumerate_acquired(candidate, {URL: MENU})
        self.assertEqual(calls, [URL])
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('waiting_inspection', 'exclude'))
        with self.repo.connection() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM discovery_records WHERE source_id=?', (target['id'],))]
            self.assertEqual(len(rows), 6)
            self.assertEqual({row['outcome'] for row in rows if 'Processo seletivo' in row['payload']}, {'unsupported_selection_kind'})
            workspaces = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces')]
            self.assertEqual(workspaces, [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_inspection' AND state='queued'").fetchone()[0], 2)
            coverage = [dict(row) for row in db.execute('SELECT * FROM ingestion_coverage WHERE channel_id=?', (acquired['reader']['channel_id'],))]
            self.assertEqual({row['state'] for row in coverage}, {'blocked'})
            receipt = json.loads(coverage[0]['payload'])['latest_batch']['pages'][0]['menu_receipt']
            self.assertEqual(receipt['rejected_rows'], 1)
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        # Revalidation tests technical capability independently of missing pagination exhaustion.
        with self.repo.connection() as db:
            db.execute('UPDATE source_validation_tasks SET next_check_at=0 WHERE source_id=?', (candidate,))
        with patch('collectors.sources.fetch', return_value=MENU):
            rechecked, _ = self.validate_pages(candidate, {URL: MENU})
        self.assertEqual(rechecked['reader']['state'], 'enumeration_ready')
        self.assertFalse(rechecked['protocol_validation']['listing_receipt']['listing_complete'])

    def test_acquired_menu_preserves_tenant_namespace_and_observed_redirect_base(self):
        namespace = URL + '?tenant=one'
        candidate = self.discover_unknown_institution(namespace)
        body = re.sub(rb'href="(/concursos[^"?#]*)"',
            lambda match: b'href="' + match[1] + b'?tenant=one"', MENU)
        observed = URL + '/rendered/?tenant=one'
        response = _ResponseBody(body, {'url': namespace, 'final_url': observed, 'status': 200})
        acquired, _ = self.validate_pages(candidate, {namespace: response})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(acquired['url'], namespace)
        self.assertEqual(acquired['definition']['url'], observed)
        self.assertEqual(acquired['definition']['config']['namespace_query'], {'tenant': 'one'})
        rows, metadata = parse_html(body, acquired['definition'], observed)
        self.assertTrue(all('tenant=one' in row['url'] for row in rows))
        mutated = body.replace(b'/concursos/11?tenant=one', b'/concursos/11?tenant=two')
        rows, metadata = parse_html(mutated, acquired['definition'], observed)
        self.assertFalse(any(row['record_locator']['native_id'] == 'teacher' for row in rows))
        rejected = next(row for row in metadata['menu_receipt']['rows'] if row['native_id'] == 'teacher')
        self.assertEqual(rejected['reason'], 'out_of_namespace')

    def test_acquisition_rejects_cross_tenant_redirect_without_fetching_target(self):
        namespace = URL + '?tenant=one'
        candidate = self.discover_unknown_institution(namespace)
        response = _ResponseBody(MENU, {'url': namespace, 'final_url': URL + '?tenant=two', 'status': 200})
        acquired, requested = self.validate_pages(candidate, {namespace: response})
        self.assertEqual([url for url, _ in requested], [namespace])
        self.assertNotEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(acquired['protocol_validation']['status'], 'blocked')
        self.assertIsNone(acquired['definition'])

    def test_existing_card_capability_survives_unknown_end_but_not_structural_failure(self):
        candidate = self.discover_unknown_institution()
        body = SECOND.replace(b'<p class="end-of-results">Fim dos resultados</p>', b'')
        acquired, _ = self.validate_pages(candidate, {URL: body})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertFalse(acquired['protocol_validation']['listing_receipt']['complete'])
        with self.repo.connection() as db:
            db.execute('UPDATE source_validation_tasks SET next_check_at=0 WHERE source_id=?', (candidate,))
        with patch('collectors.sources.fetch', return_value=body):
            checked, _ = self.validate_pages(candidate, {URL: body})
        self.assertEqual(checked['reader']['state'], 'enumeration_ready')
        self.assertEqual(checked['protocol_validation']['listing_receipt']['failure'], 'pagination_unproven')
        with self.repo.connection() as db:
            db.execute('UPDATE source_validation_tasks SET next_check_at=0 WHERE source_id=?', (candidate,))
        with patch('collectors.sources.fetch', return_value=b'<main><p>No cards</p></main>'):
            broken, _ = self.validate_pages(candidate, {URL: body})
        self.assertEqual(broken['reader']['state'], 'broken')
        self.assertEqual(broken['definition'], checked['definition'])


class InstitutionMenuSqliteTest(MenuWorkerAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: contracts.IngestionContractsTest.repository(None, path))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InstitutionMenuPostgresTest(MenuWorkerAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
