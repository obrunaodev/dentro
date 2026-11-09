"""Test pagination evidence using official and synthetic listing layouts."""
import unittest
import json
import os
import tempfile
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

from collectors.listing_records import parse_record_listing
from collectors.pagination_evidence import advance_evidence
from collectors.sources import _next_page
from collectors.protocols import parse_json
from collectors.listing_records import ListingTree
from app.ingestion_institution_cards import _pagination_recipe
from app.ingestion_institution_listing import acquire_institution_listing
from app.ingestion_listing import enumerate_listing
from app.ingestion_listing import request_listing
from app.ingestion_registry import validate_reader_result, _include_listing_identities
from app.ingestion_storage import transaction
from test_ingestion_listing_redirects import ListingRedirectAssertions
import test_ingestion_contracts as contracts


class PaginationEvidenceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        env.start()
        self.addCleanup(env.stop)
        self.source = {'adapter': 'json', 'config': {'record_mapping': {},
            'pagination': {'parameter': 'page', 'page_size': 5, 'total_path': 'total'}}}
        self.cursor = {'source': 'test', 'start_date': '2021-01-01', 'end_date': '2026-11-07', 'page': 1}

    def test_html_error_page_cannot_look_like_a_verified_empty_listing(self):
        source = {'allowed_hosts': ['example.org'], 'path_prefix': '/', 'config': {
            'listing_tag': 'main', 'record_reader': {'record': {'tag': 'article'},
                'link': {'tag': 'a'}, 'fields': {'title': {'tag': 'h2'}},
                'id_attribute': 'data-id', 'kind': 'contest_candidate', 'empty': {'class': 'empty'}}}}
        page = b'<html><head><title>Access denied</title></head><body><main><p class="empty">No records</p></main></body></html>'
        with self.assertRaisesRegex(ValueError, 'error page'):
            parse_record_listing(page, source, 'https://example.org/list')
        legitimate = b'<html><head><title>Concursos</title></head><body><main><p class="empty">No records</p></main></body></html>'
        records, evidence = parse_record_listing(legitimate, source, 'https://example.org/list')
        self.assertEqual(records, [])
        self.assertEqual(evidence['exhaustion'], 'explicit_end')

    def test_configured_publisher_cap_cannot_claim_complete_coverage(self):
        self.source['config']['pagination']['result_cap'] = 2
        _, reason = advance_evidence(self.source, self.cursor, {'count': 2, 'total': 2},
                                     'a' * 64, 'https://example.org/?p=1', [])
        self.assertEqual(reason, 'publisher_result_cap_reached')
        _, below_cap = advance_evidence(self.source, self.cursor, {'count': 1, 'total': 1},
                                        'b' * 64, 'https://example.org/?p=1', [])
        self.assertIsNone(below_cap)

    def test_publisher_result_cap_configuration_is_validated(self):
        from collectors.source_config import _public_request
        for value in (0, -1, 1000001, True, '2'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _public_request({'pagination': {'result_cap': value}})
        _public_request({'pagination': {'result_cap': 2}})

    def test_pagination_evidence_limit_reports_gap(self):
        digests = [format(number, '064x') for number in range(1000)]
        prior = {'rows': 1000, 'digests': digests, 'urls': digests,
                 'total': None, 'bounds': None, 'partition': None}
        cursor = {**self.cursor, 'page': 1001, 'pagination_evidence': prior}
        _, reason = advance_evidence(self.source, cursor, {'count': 1, 'total': None},
                                     format(1001, '064x'), 'https://example.org/?p=1001', [])
        self.assertEqual(reason, 'pagination_evidence_budget_exhausted')

    def test_total_uses_actual_rows_and_preserves_dates_across_pages(self):
        first = {'count': 2, 'total': 4, 'exhaustion': 'unknown'}
        progress, reason = advance_evidence(self.source, self.cursor, first, 'a' * 64, 'https://example.org/?p=1',
                                            [{'published_at': '2025-01-01'}])
        self.assertIsNone(reason)
        following = _next_page(self.source, self.cursor, first)
        self.assertEqual(following['page'], 2)
        following['pagination_evidence'] = progress
        second = {'count': 2, 'total': 4, 'exhaustion': 'unknown'}
        progress, reason = advance_evidence(self.source, following, second, 'b' * 64, 'https://example.org/?p=2',
                                            [{'published_at': '2022-01-01'}, {'published_at': None}])
        self.assertIsNone(reason)
        self.assertIsNone(_next_page(self.source, following, second))
        self.assertEqual(progress['rows'], 4)
        self.assertEqual(progress['bounds'], {'from_date': '2022-01-01', 'to_date': '2025-01-01'})

    def test_publisher_row_count_precedes_configured_filtering(self):
        source = {'adapter': 'json', 'allowed_hosts': ['example.org'], 'path_prefix': '/portal',
                  'config': {'items_path': 'items', 'fields': {'title': 'title', 'url': 'url'},
                             'filters': {'kind': ['public']}, 'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate'},
                             'pagination': {'total_path': 'total'}}}
        body = json.dumps({'items': [{'id': 1, 'title': 'A', 'url': '/portal/a', 'kind': 'public'},
                                     {'id': 2, 'title': 'B', 'url': '/portal/b', 'kind': 'other'}], 'total': 2}).encode()
        rows, metadata = parse_json(body, source, 'https://example.org/portal')
        self.assertEqual(len(rows), 1)
        self.assertEqual((metadata['count'], metadata['raw_rows'], metadata['excluded_rows']), (2, 2, 1))
        progress, reason = advance_evidence(source, self.cursor, metadata, 'a' * 64, 'https://example.org/portal', rows)
        self.assertIsNone(reason)
        self.assertEqual(progress['rows'], 2)
        self.assertIsNone(_next_page(source, self.cursor, metadata))

    def test_nonconsecutive_repeat_and_changed_total_are_blocked(self):
        first = {'count': 1, 'total': 3}
        progress, _ = advance_evidence(self.source, self.cursor, first, 'a' * 64, 'https://example.org/?p=1', [])
        cursor = {**self.cursor, 'page': 2, 'pagination_evidence': progress}
        progress, _ = advance_evidence(self.source, cursor, {'count': 1, 'total': 3}, 'b' * 64, 'https://example.org/?p=2', [])
        cursor = {**cursor, 'page': 3, 'pagination_evidence': progress}
        _, reason = advance_evidence(self.source, cursor, {'count': 1, 'total': 3}, 'a' * 64, 'https://example.org/?p=3', [])
        self.assertEqual(reason, 'publisher_pagination_cycle')
        _, reason = advance_evidence(self.source, cursor, {'count': 1, 'total': 4}, 'c' * 64, 'https://example.org/?p=3', [])
        self.assertEqual(reason, 'publisher_total_changed')

    def test_identity_reconciliation_budget_cannot_claim_completion(self):
        identities = {str(number) for number in range(100000)}
        self.assertEqual(_include_listing_identities({'record_keys': ['next'], 'identity_rows': 1}, identities),
                         'pagination_identity_budget_exhausted')

    def test_untracked_resumed_cursor_cannot_reconcile_advertised_total(self):
        cursor = {**self.cursor, 'page': 2}
        meta = {'count': 1, 'total': 2, 'exhaustion': 'unknown'}
        progress, _ = advance_evidence(self.source, cursor, meta, 'a' * 64, 'https://example.org/?p=2', [])
        self.assertIsNone(progress['rows'])
        self.assertIsNotNone(_next_page(self.source, cursor, meta))

    def test_legacy_untyped_json_keeps_its_previous_page_size_policy(self):
        source = {'adapter': 'json', 'config': {'pagination': {'parameter': 'page', 'page_size': 5}}}
        self.assertIsNone(_next_page(source, self.cursor, {'count': 2, 'total': 3}))

    def test_ignored_configured_date_filter_is_not_accepted(self):
        self.source['config']['request'] = {'query': {'start': '{from_date}', 'end': '{to_date}'}}
        _, reason = advance_evidence(self.source, self.cursor, {'count': 1, 'total': 1}, 'a' * 64,
                                     'https://example.org/', [{'published_at': '2020-12-31'}])
        self.assertEqual(reason, 'publisher_date_filter_mismatch')

    def test_official_almg_archive_next_link_is_scoped_to_navigation(self):
        root = 'https://www.almg.gov.br/transparencia/concursos-publicos/editais/edital-1-2022/'
        source = {'allowed_hosts': ['www.almg.gov.br'], 'path_prefix': '/transparencia/concursos-publicos/',
                  'config': {'listing_tag': 'main', 'record_reader': {
                      'record': {'tag': 'article', 'class': 'col-12'},
                      'link': {'tag': 'a', 'class': 'link-gray-700'},
                      'fields': {'title': {'tag': 'h2'}, 'published_at': {'tag': 'small', 'class': 'text-gray-550'}},
                      'kind': 'publication',
                      'pagination_scope': {'tag': 'nav', 'where': {'aria-label': 'Páginas'}},
                      'pagination_next': {'tag': 'a', 'where': {'aria-label': 'Next'}},
                      'pagination_end': {'tag': 'li', 'class': 'disabled'},
                      'pagination_total': {'tag': 'div', 'class': 'text-end'},
                      'pagination_total_label': 'documentos encontrados'}}}
        body = (Path(__file__).parent / 'fixtures/almg-2026-document-archive-page3.html').read_bytes()
        rows, evidence = parse_record_listing(body, source, root + '?pagina=3')
        self.assertEqual(len(rows), 5)
        self.assertEqual(evidence['next_url'], root + '?pagina=4')
        self.assertEqual(evidence['exhaustion'], 'unknown')
        self.assertEqual(evidence['total'], 236)
        following_body = (Path(__file__).parent / 'fixtures/almg-2026-document-archive-page4.html').read_bytes()
        following, next_evidence = parse_record_listing(following_body, source, evidence['next_url'])
        self.assertEqual(len(following), 5)
        self.assertFalse({row['url'] for row in rows} & {row['url'] for row in following})
        self.assertEqual(min(row['published_at'] for row in following), '2025-09-12')
        self.assertEqual(max(row['published_at'] for row in rows), '2026-08-22')
        self.assertEqual(next_evidence['next_url'], root + '?pagina=5')
        self.assertEqual(next_evidence['exhaustion'], 'unknown')
        last_body = (Path(__file__).parent / 'fixtures/almg-2026-document-archive-page48.html').read_bytes()
        last, last_evidence = parse_record_listing(last_body, source, root + '?pagina=48')
        self.assertEqual((len(last), last_evidence['total']), (1, 236))
        self.assertIsNone(last_evidence['next_url'])
        self.assertEqual(last_evidence['exhaustion'], 'explicit_end')
        self.assertEqual(last[0]['published_at'], '2022-07-06')

    def test_card_discovery_infers_only_scoped_official_navigation(self):
        tree = ListingTree()
        tree.feed('<main><nav aria-label="Pages"><a aria-label="Next" href="?page=2">Next</a></nav></main>')
        recipe = _pagination_recipe(tree.root, 'https://example.org/contests')
        self.assertEqual(recipe['pagination_scope'], {'tag': 'nav', 'where': {'aria-label': 'Pages'}})
        self.assertEqual(recipe['pagination_next'], {'tag': 'a', 'where': {'aria-label': 'Next'}})
        outside = ListingTree()
        outside.feed('<nav aria-label="Pages"><a aria-label="Next" href="https://elsewhere.example/page">Next</a></nav>')
        self.assertIsNone(_pagination_recipe(outside.root, 'https://example.org/contests'))

    def test_acquired_card_reader_retains_navigation_recipe(self):
        root = 'https://example.org/portal'
        entry = {'id': 'sample', 'kind': 'institution', 'url': root, 'label': 'Fundação Aurora',
                 'jurisdiction': 'federal', 'branch': 'executive',
                 'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        listing = '''<div class="shell"><h1>Concursos e processos seletivos</h1><section class="area">
          <div class="card"><h2>Concurso Público - Edital 09/2026</h2><p>Fundação Aurora</p>
          <a href="/portal/contest/9">Ver detalhes</a></div>
          <div class="card"><h2>Concurso Público - Edital 08/2026</h2><p>Fundação Aurora</p>
          <a href="/portal/contest/8">Ver detalhes</a></div></section>
          <nav aria-label="Pages"><a aria-label="Next" href="?page=2">Next</a></nav></div>'''.encode()
        detail = '''<div class="shell"><h1>Concurso Público - Edital 09/2026</h1>
          <p>Fundação Aurora</p><a href="/portal/opening.pdf">Edital</a></div>'''.encode()
        result = {'pages': [{'url': root}]}
        self.assertTrue(acquire_institution_listing(entry, listing, {'max_pages': 3, 'request_timeout_seconds': 5},
                                                     result, lambda *args, **kwargs: detail), result)
        reader = entry['proposed_definition']['config']['record_reader']
        self.assertEqual(reader['pagination_next']['where'], {'aria-label': 'Next'})
        _, evidence = parse_record_listing(listing, entry['proposed_definition'], root)
        self.assertEqual(evidence['next_url'], root + '?page=2')
        no_nav = listing.replace(b'<nav aria-label="Pages"><a aria-label="Next" href="?page=2">Next</a></nav>', b'')
        rows, evidence = parse_record_listing(no_nav, entry['proposed_definition'], root)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(evidence['next_url'])
        self.assertEqual(evidence['exhaustion'], 'unknown')


class QueuePaginationAssertions(ListingRedirectAssertions):
    def test_spreadsheet_blank_and_filtered_rows_do_not_look_like_duplicates(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['adapter'] = 'spreadsheet'
        entry['definition']['config'] = {'sheet': 'Publications', 'fields': {'title': 'Title', 'url': 'URL'},
            'record_mapping': {'id_path': 'ID', 'kind': 'contest_candidate'}, 'filters': {'Kind': ['public']}}
        self.registry.revise(entry, entry['revision'], 'filtered workbook pagination fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Publications" r:id="r1"/></sheets></workbook>')
            archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
            rows = [('ID', 'Title', 'URL', 'Kind'), ('1', 'Concurso 01/2026', '/journal/1', 'public'),
                    ('2', 'Other', '/journal/2', 'other'), ('', '', '', '')]
            xml = ''.join('<row r="%d">%s</row>' % (index, ''.join(
                '<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>' % (chr(65 + col), index, value)
                for col, value in enumerate(values))) for index, values in enumerate(rows, 1))
            archive.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + xml + '</sheetData></worksheet>')
        with patch('collectors.sources.fetch', return_value=output.getvalue()):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT state FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()[0], 'bounded_complete')

    def test_known_result_cap_blocks_completion_and_keeps_candidates(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 5,
                                                        'total_path': 'total', 'result_cap': 2}
        self.registry.revise(entry, entry['revision'], 'known publisher result cap fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        body = json.dumps({'items': [self.record('one'), self.record('two', notice='02/2026')],
                           'end': True, 'total': 2}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['applied_generation']),
                             ('blocked', 'publisher_result_cap_reached', 0))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)
            coverage = db.execute("SELECT state FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()[0]
            self.assertNotEqual(coverage, 'bounded_complete')

    def test_repeated_record_on_different_pages_cannot_satisfy_total(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 1, 'total_path': 'total'}
        self.registry.revise(entry, entry['revision'], 'overlapping records fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        first = json.dumps({'items': [self.record('one')], 'end': False, 'total': 2}).encode()
        last = json.dumps({'items': [self.record('one', excerpt='Updated text')], 'end': True, 'total': 2}).encode()
        with patch('collectors.sources.fetch', side_effect=[first, last]):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['applied_generation']),
                             ('blocked', 'publisher_duplicate_records', 0))
            coverage = db.execute("SELECT state FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()[0]
            self.assertNotEqual(coverage, 'bounded_complete')

    def test_scoped_html_total_and_disabled_next_complete_two_pages(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['adapter'] = 'html'
        entry['definition']['config'] = {'listing_tag': 'main', 'record_reader': {
            'record': {'tag': 'article'}, 'link': {'tag': 'a'}, 'fields': {'title': {'tag': 'h2'}},
            'kind': 'contest_candidate', 'pagination_scope': {'tag': 'nav', 'id': 'pages'},
            'pagination_next': {'tag': 'a', 'where': {'aria-label': 'Next'}},
            'pagination_end': {'tag': 'li', 'class': 'disabled'},
            'pagination_total': {'tag': 'p', 'class': 'total'}, 'pagination_total_label': 'results'}}
        self.registry.revise(entry, entry['revision'], 'scoped html pagination fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        first = b'<main><p class="total">2 results</p><article><h2>Concurso 01/2026</h2><a href="/journal/1">Detalhes</a></article><nav id="pages"><li><a aria-label="Next" href="?page=2">Next</a></li></nav></main>'
        last = b'<main><p class="total">2 results</p><article><h2>Concurso 02/2026</h2><a href="/journal/2">Detalhes</a></article><nav id="pages"><li class="disabled"><a aria-label="Next" href="#">Next</a></li></nav></main>'
        with patch('collectors.sources.fetch', side_effect=[first, last]):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            row = db.execute("SELECT state,payload FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()
            self.assertEqual(row['state'], 'bounded_complete')
            self.assertEqual(json.loads(row['payload'])['chain']['pages'], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)

    def test_terminal_page_cannot_contradict_publisher_total(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 5, 'total_path': 'total'}
        self.registry.revise(entry, entry['revision'], 'contradictory publisher total fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        body = json.dumps({'items': [self.record('one')], 'end': True, 'total': 2}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['applied_generation']),
                             ('blocked', 'publisher_total_mismatch', 0))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 1)

    def test_legacy_cursor_replays_frozen_window_without_claiming_completion(self):
        self.configure()
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_listing_requests').fetchone()[0])
            window = payload['active_cycle']['input']['window']
            cursor = {'source': self.source, 'page': 2, 'start_date': window['from_date'], 'end_date': window['to_date']}
            db.execute('UPDATE ingestion_listing_requests SET cursor=?', (json.dumps(cursor),))
        body = json.dumps({'items': [self.record('two')], 'end': False, 'next': '?page=3'}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,cursor,applied_generation,payload FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['cursor'], row['applied_generation']),
                             ('ready', 'pagination_history_replay', None, 0))
            self.assertEqual(json.loads(row['payload'])['pagination_replay']['previous_page'], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 1)
        replay = json.dumps({'items': [self.record('one')], 'end': True, 'next': None}).encode()
        with patch('collectors.sources.fetch', return_value=replay):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)

    def test_short_first_page_reconciles_total_for_exact_window(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 5, 'total_path': 'total'}
        self.registry.revise(entry, entry['revision'], 'actual row count fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        first = json.dumps({'items': [self.record('one'), self.record('two', notice='02/2026')],
                            'end': False, 'total': 3}).encode()
        last = json.dumps({'items': [self.record('three', notice='03/2026')], 'end': True, 'total': 3}).encode()
        with patch('collectors.sources.fetch', side_effect=[first, last]):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            row = db.execute("SELECT state,payload FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()
            self.assertEqual(row['state'], 'bounded_complete')
            payload = json.loads(row['payload'])
            self.assertEqual(payload['chain']['pages'], 2)
            self.assertEqual(payload['latest_batch']['pages'][0]['pagination_evidence']['rows'], 3)
            self.assertFalse(payload['national_coverage_verified'])

    def test_missing_terminal_evidence_does_not_complete_listing(self):
        self.configure()
        body = json.dumps({'items': [self.record('one')], 'end': False, 'next': None}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['applied_generation']),
                             ('blocked', 'pagination_unproven', 0))

    def test_unchanged_historical_refresh_preserves_frontier(self):
        self.configure()
        definition = {**self.entry['definition'], 'registry_id': self.entry['id']}
        request_listing(self.repo, self.source, definition, lane='historical')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=? WHERE job_key=?",
                       (9999999999, 'listing:' + self.source + ':current'))
        first = json.dumps({'items': [self.record('one')], 'end': False, 'next': '?page=2'}).encode()
        with patch('collectors.sources.fetch', return_value=first):
            job = self.queue.claim(['ingestion_listing'])
            self.assertEqual(job['payload']['lane'], 'historical')
            self.assertEqual(enumerate_listing(self.repo, job).outcome, 'ready')
        with self.repo.connection() as db:
            before = db.execute("SELECT cursor,desired_generation FROM ingestion_listing_requests WHERE lane='historical'").fetchone()
            saved = (before['cursor'], before['desired_generation'])
        self.assertEqual(request_listing(self.repo, self.source, definition, lane='historical'), 1)
        with self.repo.connection() as db:
            after = db.execute("SELECT cursor,desired_generation FROM ingestion_listing_requests WHERE lane='historical'").fetchone()
            self.assertEqual((after['cursor'], after['desired_generation']), saved)

    def test_page_failure_keeps_cursor_and_retry_finishes(self):
        self.configure()
        first = json.dumps({'items': [self.record('one')], 'end': False,
                            'next': '?page=2'}).encode()
        second = json.dumps({'items': [self.record('two', notice='02/2026')], 'end': True,
                             'next': None}).encode()
        with patch('collectors.sources.fetch', return_value=first):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
        with patch('collectors.sources.fetch', side_effect=OSError('publisher unavailable')):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
        with self.repo.connection() as db:
            row = db.execute('SELECT cursor,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual(json.loads(row['cursor'])['page'], 2)
            self.assertEqual(row['applied_generation'], 0)
        with patch('collectors.sources.fetch', return_value=second):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')

    def test_nonconsecutive_page_loop_blocks_with_specific_reason(self):
        self.configure()
        first = json.dumps({'items': [self.record('one')], 'end': False, 'next': '?page=2'}).encode()
        second = json.dumps({'items': [self.record('two', notice='02/2026')], 'end': False,
                             'next': '?page=1'}).encode()
        with patch('collectors.sources.fetch', side_effect=[first, second, first]):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['state'], row['reason'], row['applied_generation']),
                             ('blocked', 'publisher_pagination_cycle', 0))


class QueuePaginationSqliteTest(QueuePaginationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class QueuePaginationPostgresTest(QueuePaginationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
