"""Replay category navigation and local single-edition hubs without inventing identity."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import base64
import gzip
import json
import os
import unittest
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from pathlib import Path

from collectors.institution_hierarchy import parse_hierarchy_listing, validate_hierarchy_reader
from unittest.mock import patch
from urllib.error import URLError
from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_authority import publisher_scope
from app.worker import process_job
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts

ROOT = 'https://official.example.org/concursos/'
READER = {'mode': 'institution_hierarchy', 'content': {'tag': 'div', 'class': 'content'},
          'purpose': {'tag': 'span', 'where': {'aria-current': 'page'}}}


def source(reader=READER):
    return {'url': ROOT, 'allowed_hosts': ['official.example.org'], 'path_prefix': '/concursos/',
            'role': 'institution', 'config': {'record_reader': reader}}


def page(body, title='Concursos'):
    return ('<section><p><span aria-current="page">' + title + '</span></p>'
            '<div class="content">' + body + '</div></section>').encode()


class InstitutionHierarchyParserTest(unittest.TestCase):
    def test_all_categories_remain_navigation_without_role_filter_or_identity_defaults(self):
        body = page('<div><a id="staff" href="staff/"><h3>Servidores</h3></a>'
                    '<a id="teachers" href="teachers/"><h3>Docentes</h3></a>'
                    '<a id="trainees" href="trainees/"><h3>Estagiários</h3></a></div>')
        rows, metadata = parse_hierarchy_listing(body, source(), ROOT)
        self.assertEqual([row['record_type'] for row in rows], ['navigation'] * 3)
        self.assertEqual([row['title'] for row in rows], ['Servidores', 'Docentes', 'Estagiários'])
        self.assertEqual(len(metadata['hierarchy_edges']), 3)
        self.assertEqual(metadata['exhaustion'], 'unknown')


class InstitutionHierarchyWorkerSqliteTest(unittest.TestCase):
    setUp = IntegratedReleaseAssertions.setUp
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    run_job = IntegratedReleaseAssertions.run_job
    select = IntegratedReleaseAssertions.select
    repository = staticmethod(lambda path: LocalRepository(str(path)))

    def drain_listing(self, fetch):
        outcomes = []
        with patch('collectors.sources.fetch', side_effect=fetch):
            for _ in range(16):
                job = self.queue.claim(['ingestion_listing'])
                if job is None:
                    return outcomes
                outcomes.append(process_job(self.repo, self.queue, job, self.snapshot))
        self.fail('Hierarchy fixture exceeded its listing turn budget')

    def hierarchy_fixture(self, namespace=ROOT, root_body=None, hub_path='staff/', hub_body=None):
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        entry = self.registry.get(self.source)
        entry.update(url=namespace, kind='institution', definition=None, authority_status='approved')
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': namespace,
            'verified_namespace': namespace, 'verified_scope': publisher_scope(entry),
            'verified_institution': 'Instituição Federal'}
        self.registry.revise(entry, entry['revision'], 'isolated hierarchy authority fixture')
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        root = page('<a id="staff" href="staff/"><h3>Servidores</h3></a>'
                    '<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        hub = page('<p>1º CONCURSO PÚBLICO PARA ANALISTA</p><ul><li>'
                   '<a href="documents/">Editais e demais documentos do concurso</a></li></ul>', 'Concursos Servidores')
        pages = {namespace: root if root_body is None else root_body,
                 namespace + hub_path: hub if hub_body is None else hub_body}
        requested = []
        def fetch(url, **options):
            requested.append(url)
            if url not in pages:
                raise URLError('fixture unavailable category')
            return pages[url]
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        current = self.registry.get(self.source)
        self.assertEqual(current['reader']['state'], 'enumeration_ready')
        self.assertEqual(current['definition']['config']['record_reader']['mode'], 'institution_hierarchy')
        from app.ingestion_listing import request_listing
        definition = self.select()
        request_listing(self.repo, definition['id'], definition)
        return pages, fetch, definition, requested

    def test_unknown_institution_acquires_hierarchy_and_checkpoints_each_branch(self):
        pages, fetch, definition, requested = self.hierarchy_fixture()
        root = pages[ROOT]
        from app.ingestion_listing import request_listing
        self.assertEqual(self.drain_listing(fetch), ['ready', 'ready', 'blocked'])
        with self.repo.connection() as db:
            rows = db.execute('SELECT kind,payload FROM discovery_records WHERE source_id=?', (definition['id'],)).fetchall()
            self.assertEqual(sorted(row['kind'] for row in rows), ['contest_candidate', 'navigation', 'navigation'])
            listing = db.execute('SELECT state,cursor FROM ingestion_listing_requests WHERE source_id=?', (definition['id'],)).fetchone()
            self.assertEqual(listing['state'], 'blocked')
            self.assertEqual(json.loads(listing['cursor'])['hierarchy']['frontier'], [])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_pages WHERE source_id=?', (definition['id'],)).fetchone()[0], 2)
            candidate = db.execute("SELECT record_key,revision FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                   (definition['id'],)).fetchone()
        from app.ingestion_record_context import evidence_context, require_record_context
        from app.ingestion_routes import RouteChanged
        from app.ingestion_storage import transaction
        old = evidence_context(self.repo, definition['id'], candidate['record_key'], candidate['revision'])
        # Removed edges remain forensic discovery rows, but must stop authorizing descendants.
        pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        now = datetime.now(timezone.utc)
        request_listing(self.repo, definition['id'], definition, refresh_token=(now + timedelta(seconds=1)).isoformat())
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, definition['id'], candidate['record_key'], candidate['revision'])
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_record_context(db, old)
        # An unchanged hub under a new parent receipt needs a new contextual revision.
        pages[ROOT] = root.replace(b'</section>', b'<!-- refreshed wrapper --></section>')
        request_listing(self.repo, definition['id'], definition, refresh_token=(now + timedelta(seconds=2)).isoformat())
        self.drain_listing(fetch)
        with self.repo.connection() as db:
            revised = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                                 (definition['id'], candidate['record_key'])).fetchone()[0]
        self.assertGreater(revised, candidate['revision'])
        evidence_context(self.repo, definition['id'], candidate['record_key'], revised)
        request_listing(self.repo, definition['id'], definition, refresh_token=(now + timedelta(seconds=3)).isoformat())
        self.drain_listing(fetch)
        with self.repo.connection() as db:
            unchanged = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                                   (definition['id'], candidate['record_key'])).fetchone()[0]
        self.assertEqual(unchanged, revised)

    def test_hub_has_one_candidate_at_owned_documents_link_and_no_inferred_notice(self):
        body = page('<p>1º CONCURSO PÚBLICO PARA ANALISTA E TÉCNICO</p>'
                    '<ul><li><a href="documents/">Editais e demais documentos do concurso</a></li></ul>'
                    '<ul><li><a href="faq/">Dúvidas frequentes</a></li></ul>', 'Concursos Servidores')
        rows, metadata = parse_hierarchy_listing(body, source(), ROOT + 'staff/')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['record_type'], 'contest_candidate')
        self.assertEqual(rows[0]['url'], ROOT + 'staff/documents/')
        self.assertEqual(rows[0]['contest_metadata'], {})
        self.assertEqual(rows[0]['title'], '1º CONCURSO PÚBLICO PARA ANALISTA E TÉCNICO')
        self.assertEqual(metadata['hierarchy_edges'], [])

    def test_ambiguous_hubs_and_unrelated_purpose_never_create_candidates(self):
        cases = [page('<p>Concurso Público A</p><p>Concurso Público B</p>'),
                 page('<p>Concurso Público A</p><div><a href="x">Editais e documentos</a></div>'),
                 page('<a href="x"><h3>Staff</h3></a>', 'Perguntas sobre concursos')]
        for body in cases:
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_hierarchy_listing(body, source(), ROOT)

    def test_rejected_namespace_edges_are_accounted_and_never_candidates(self):
        rows, metadata = parse_hierarchy_listing(page('<a href="https://other.example.org/"><h3>Staff</h3></a>'), source(), ROOT)
        self.assertEqual(rows, [])
        self.assertEqual(metadata['unresolved_rows'], 1)
        self.assertEqual(metadata['hierarchy_receipt']['rows'][0]['reason'], 'out_of_namespace')

    def test_mode_rejects_mixed_ordinary_fields(self):
        with self.assertRaises(ValueError):
            validate_hierarchy_reader({**READER, 'record': {'tag': 'article'}})

    def test_actual_trf6_three_page_cohort_is_four_categories_one_edition_not_sixteen(self):
        artifact = json.loads((Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-trf6-canary.json').read_text())
        requests = artifact['requests']
        root = requests[0]['requested_url']
        configured = {'url': root, 'allowed_hosts': ['portal.trf6.jus.br'], 'path_prefix': '/concursos-2/',
            'role': 'institution', 'config': {'record_reader': {**READER,
                'content': {'tag': 'div', 'class': 'ct-inner-content'}}}}
        body = lambda row: gzip.decompress(base64.b64decode(row['body']))
        rows, metadata = parse_hierarchy_listing(body(requests[0]), configured, root)
        self.assertEqual({row['title'] for row in rows}, {'Magistrados', 'Servidores', 'Estagiários', 'Residência Jurídica'})
        self.assertTrue(all(row['record_type'] == 'navigation' for row in rows))
        candidates, _ = parse_hierarchy_listing(body(requests[1]), configured, requests[1]['requested_url'])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['url'], requests[2]['requested_url'])
        self.assertIsNone(candidates[0]['institution'])
        self.assertEqual(candidates[0]['contest_metadata'], {})
        self.assertEqual(metadata['exhaustion'], 'unknown')

    def test_original_trf6_bytes_acquire_and_enumerate_through_real_workers(self):
        from collectors.http_cache import _ResponseBody
        artifact = json.loads((Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-trf6-canary.json').read_text())
        root, staff, documents = artifact['requests']
        unpack = lambda row: _ResponseBody(gzip.decompress(base64.b64decode(row['body'])), row['http_evidence'])
        namespace = root['requested_url']
        pages, fetch, definition, requested = self.hierarchy_fixture(namespace, unpack(root),
            staff['requested_url'][len(namespace):], unpack(staff))
        self.assertEqual(self.drain_listing(fetch), ['ready', 'ready', 'ready', 'ready', 'blocked'])
        with self.repo.connection() as db:
            records = db.execute('SELECT kind,payload FROM discovery_records WHERE source_id=?', (definition['id'],)).fetchall()
            candidates = [json.loads(row['payload']) for row in records if row['kind'] == 'contest_candidate']
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]['url'], documents['requested_url'])
            self.assertEqual(sum(row['kind'] == 'navigation' for row in records), 4)
            batch = json.loads(db.execute('SELECT result FROM source_runs WHERE source_id=? ORDER BY id DESC LIMIT 1',
                                         (definition['id'],)).fetchone()[0])['search_batch']
            self.assertEqual(len(batch['hierarchy_gaps']), 3)
        self.assertNotIn(documents['requested_url'], requested)

    def test_parent_change_before_child_fetch_cancels_without_requesting_removed_edge(self):
        from app.ingestion_listing import request_listing
        pages, fetch, definition, requested = self.hierarchy_fixture()
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        held = self.queue.claim(['ingestion_listing'])
        request_listing(self.repo, definition['id'], definition, lane='historical')
        pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        before = list(requested)
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(process_job(self.repo, self.queue, held, self.snapshot), 'superseded')
        self.assertEqual(requested, before)

    def test_parent_change_during_child_fetch_prevents_its_observation_commit(self):
        from app.ingestion_listing import request_listing
        pages, fetch, definition, requested = self.hierarchy_fixture()
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        held = self.queue.claim(['ingestion_listing'])
        request_listing(self.repo, definition['id'], definition, lane='historical')
        competing = self.queue.claim(['ingestion_listing'])
        entered, release = Event(), Event()
        def child_response(url, **options):
            if url == ROOT:
                return page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
            self.assertEqual(url, ROOT + 'staff/')
            entered.set()
            if not release.wait(5):
                raise TimeoutError('Fixture did not release the held child HTTP response')
            return pages[url]
        with patch('collectors.sources.fetch', side_effect=child_response), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(process_job, self.repo, self.queue, held, self.snapshot)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(process_job(self.repo, self.queue, competing, self.snapshot), 'ready')
            finally:
                release.set()
            self.assertEqual(future.result(timeout=5), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                        (definition['id'],)).fetchone()[0], 0)

    def test_global_budget_persists_gap_and_terminal_cursor_without_refetching_root(self):
        from app.ingestion_listing import request_listing
        pages, fetch, definition, requested = self.hierarchy_fixture()
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        with self.repo.connection() as db:
            row = db.execute('SELECT cursor FROM ingestion_listing_requests WHERE source_id=?', (definition['id'],)).fetchone()
            cursor = json.loads(row['cursor'])
            cursor['hierarchy']['pages'] = 100
            db.execute('UPDATE ingestion_listing_requests SET cursor=? WHERE source_id=?',
                       (json.dumps(cursor), definition['id']))
        before = list(requested)
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        self.assertEqual(requested, before)
        request_listing(self.repo, definition['id'], definition)
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        with self.repo.connection() as db:
            row = db.execute('SELECT state,cursor FROM ingestion_listing_requests WHERE source_id=?', (definition['id'],)).fetchone()
            self.assertEqual(row['state'], 'blocked')
            terminal = json.loads(row['cursor'])['hierarchy']
            self.assertEqual(terminal['frontier'], [])
            self.assertEqual(terminal['gaps'][-1]['reason'], 'hierarchy_budget_exhausted')

    def test_repeated_target_deduplicates_work_but_preserves_both_observed_paths(self):
        root = page('<a id="one" href="staff/"><h3>Servidores</h3></a>'
                    '<a id="two" href="staff/"><h3>Arquivo Servidores</h3></a>')
        pages, fetch, definition, requested = self.hierarchy_fixture(root_body=root)
        self.assertEqual(self.drain_listing(fetch), ['ready', 'blocked'])
        self.assertEqual(requested.count(ROOT + 'staff/'), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE source_id=? AND kind='navigation'",
                                        (definition['id'],)).fetchone()[0], 2)
            state = json.loads(db.execute('SELECT cursor FROM ingestion_listing_requests WHERE source_id=?',
                                         (definition['id'],)).fetchone()[0])['hierarchy']
            self.assertEqual(state['gaps'][0]['reason'], 'hierarchy_duplicate_or_cycle')

    def test_hierarchy_acquisition_preserves_tenant_and_rejects_foreign_target(self):
        namespace = ROOT + '?tenant=one'
        body = page('<a id="staff" href="/concursos/staff/?tenant=one"><h3>Servidores</h3></a>'
                    '<a id="foreign" href="/concursos/foreign/?tenant=two"><h3>Docentes</h3></a>')
        pages, fetch, definition, requested = self.hierarchy_fixture(namespace=namespace, root_body=body)
        self.assertEqual(definition['config']['namespace_query'], {'tenant': 'one'})
        rows, metadata = parse_hierarchy_listing(body, definition, namespace)
        self.assertEqual([row['title'] for row in rows], ['Servidores'])
        self.assertEqual(metadata['hierarchy_receipt']['rows'][1]['reason'], 'out_of_namespace')

    def test_hidden_footer_purpose_and_ambiguous_content_cannot_authorize_hierarchy(self):
        from app.ingestion_institution_hierarchy import acquire_institution_hierarchy
        entry = self.registry.get(self.source)
        entry.update(url=ROOT, kind='institution')
        good = page('<a id="staff" href="staff/"><h3>Servidores</h3></a>')
        cases = [good.replace(b'aria-current="page"', b'aria-current="page" hidden'),
                 good.replace(b'<p><span', b'<footer><p><span').replace(b'</span></p>', b'</span></p></footer>'),
                 good.replace(b'</section>', b'<div class="content"><a href="other"><h3>Outro</h3></a></div></section>')]
        for body in cases:
            with self.subTest(body=body):
                result = {'pages': [{}]}
                self.assertFalse(acquire_institution_hierarchy(entry, body, {}, result))
                self.assertEqual(result['hierarchy_acquisition']['state'], 'unsupported')

    def test_expired_child_lease_cannot_checkpoint_over_its_reclaimed_worker(self):
        pages, fetch, definition, requested = self.hierarchy_fixture()
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        held = self.queue.claim(['ingestion_listing'])
        reclaimed = []
        def expired_response(url, **options):
            self.assertEqual(url, ROOT + 'staff/')
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (held['id'],))
            next_job = self.queue.claim(['ingestion_listing'])
            self.assertEqual(next_job['id'], held['id'])
            self.assertNotEqual(next_job['lease_token'], held['lease_token'])
            reclaimed.append(next_job)
            return pages[url]
        with patch('collectors.sources.fetch', side_effect=expired_response):
            self.assertEqual(process_job(self.repo, self.queue, held, self.snapshot), 'lease_lost')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                        (definition['id'],)).fetchone()[0], 0)
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(process_job(self.repo, self.queue, reclaimed[0], self.snapshot), 'ready')
        self.assertEqual(self.drain_listing(fetch), ['blocked'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                        (definition['id'],)).fetchone()[0], 1)

    def test_changed_unsupported_hub_revokes_old_candidate_without_stopping_siblings(self):
        from app.ingestion_listing import request_listing
        from app.ingestion_record_context import evidence_context
        from app.ingestion_routes import RouteChanged
        pages, fetch, definition, requested = self.hierarchy_fixture()
        self.drain_listing(fetch)
        with self.repo.connection() as db:
            candidate = db.execute("SELECT record_key,revision FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                   (definition['id'],)).fetchone()
        evidence_context(self.repo, definition['id'], candidate['record_key'], candidate['revision'])
        pages[ROOT + 'staff/'] = page('<p>Serviço temporariamente indisponível</p>', 'Concursos Servidores')
        request_listing(self.repo, definition['id'], definition, refresh_token=datetime.now(timezone.utc).isoformat())
        self.assertEqual(self.drain_listing(fetch), ['ready', 'ready', 'blocked'])
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, definition['id'], candidate['record_key'], candidate['revision'])
        with self.repo.connection() as db:
            terminal = json.loads(db.execute('SELECT cursor FROM ingestion_listing_requests WHERE source_id=?',
                                             (definition['id'],)).fetchone()[0])['hierarchy']
        self.assertEqual({gap['reason'] for gap in terminal['gaps']},
                         {'hierarchy_branch_structure_unconfirmed', 'hierarchy_branch_unreadable'})


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InstitutionHierarchyWorkerPostgresTest(InstitutionHierarchyWorkerSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
