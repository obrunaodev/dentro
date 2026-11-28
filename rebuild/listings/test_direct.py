"""Actual PG/S3 tests for qualified direct PDFs without invented notice evidence."""
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from rebuild.evidence.cli import eligible
from rebuild.evidence.source import load_version, resolve_metadata, _resolve_metadata_locked
from rebuild.evidence.store import promote
from rebuild.evidence.test_runtime import storage
from rebuild.extraction.queue import enroll
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest
from rebuild.listings.direct_authority import ADAPTER, authority
from rebuild.listings.routes import register, recover, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.listings.store import StalePage
from rebuild.publishers.publisher import qualify, extract_page

REPO = Path(__file__).resolve().parents[2]
PDF = REPO / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace/dou-2025-07-31-section-3-page-212.pdf'


class FailCommit(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        result = super().execute(query, *args, **kwargs)
        if str(query).startswith('UPDATE public.dentro_iaia_listing_scan SET next_page=1'):
            raise ConnectionError('Injected direct final checkpoint failure')
        return result


class MetadataOnly(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        if str(query).lstrip().startswith('SELECT') and 'raw_body' in str(query):
            raise AssertionError('Metadata path selected raw PDF body')
        return super().execute(query, *args, **kwargs)


class DirectPDFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = PDF.read_bytes()
        cls.text = extract_page(cls.raw)

    def setUp(self):
        self.connection = connect()
        self.source, self.listing = 'direct-' + uuid4().hex, 'exact-page'
        self.policy = json.loads((REPO / 'rebuild/publishers/tribunal_policy.json').read_text())
        self.policy['relationship']['publisher_key'] = 'direct-test-' + uuid4().hex
        result = qualify(self.connection, self.policy, self.raw, self.text)
        self.inputs = self.configuration(self.policy, result['qualification_id'])
        self.route_policy = {'authority_url': self.policy['relationship']['publisher_url'],
            'scope': 'Reviewed exact publisher page', 'link_text': 'Reviewed exact publisher page',
            'effective_from': '2025-07-31', 'effective_until': '2025-07-31', 'adapter': ADAPTER}
        register(self.connection, self.source, self.listing, self.route_policy, self.inputs)
        self.calls = []

    def tearDown(self):
        self.connection.close()
        with connect() as cleanup, cleanup.transaction():
            runs = [row[0] for row in cleanup.execute('SELECT run_id FROM public.dentro_iaia_native_run WHERE source_key=%s', (self.source,)).fetchall()]
            cleanup.execute('DELETE FROM public.dentro_iaia_native_page_work WHERE run_id=ANY(%s)', (runs,))
            cleanup.execute('DELETE FROM public.dentro_iaia_native_run WHERE run_id=ANY(%s)', (runs,))
            cleanup.execute('DELETE FROM public.dentro_iaia_public_document_origin WHERE source_key=%s', (self.source,))
            cleanup.execute('DELETE FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (self.source,))
            scans = [row[0] for row in cleanup.execute('SELECT scan_id FROM public.dentro_iaia_listing_scan WHERE source_key=%s', (self.source,)).fetchall()]
            for table in ('discovery_candidate', 'listing_item', 'listing_page', 'listing_scan'):
                cleanup.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE scan_id=ANY(%s)', (scans,))
            cleanup.execute('DELETE FROM public.dentro_iaia_listing_route WHERE source_key=%s', (self.source,))
            key = self.policy['relationship']['publisher_key']
            cleanup.execute('DELETE FROM public.dentro_iaia_reader_qualification WHERE relationship_id IN (SELECT relationship_id FROM public.dentro_iaia_publisher_relationship WHERE publisher_key=%s)', (key,))
            cleanup.execute('DELETE FROM public.dentro_iaia_publisher_relationship WHERE publisher_key=%s', (key,))

    def configuration(self, policy, qid, revision=1):
        return {'adapter': ADAPTER, 'revision': revision, 'pages': [policy['reader']['source_url']],
                'direct': {'qualification_id': qid, 'policy': copy.deepcopy(policy)}}

    def fetcher(self, url, allowed, deadline, *, max_bytes):
        self.calls.append(url)
        self.assertEqual(allowed, [url])
        return {'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}],
                'content_type': 'application/pdf', 'sha256': digest(self.raw), 'raw': self.raw,
                'retrieved_at': datetime.now(timezone.utc).isoformat()}

    def acquire(self, **options):
        return run(self.connection, self.source, self.listing, self.inputs, route_generation=1, fetcher=self.fetcher, **options)

    def selection(self):
        return eligible(self.connection, self.source, self.listing, 10)[0]

    def test_retained_official_pdf_normal_c_to_d1_to_d2_and_zero_repeat(self):
        first = self.acquire()
        self.assertEqual(first['pages'][0]['new_versions'], 1)
        self.assertEqual(self.acquire()['pages'], [])
        self.assertEqual(len(self.calls), 1)
        publication, checksum = self.selection()
        version = load_version(self.connection, self.source, self.listing, publication, checksum)
        self.assertEqual(version.attachments[0].raw, self.raw)
        self.assertEqual(resolve_metadata(self.connection, self.source, self.listing, publication, checksum).attachments[0].content_digest, digest(self.raw))
        store = storage()
        promoted = promote(self.connection, store, self.source, self.listing, publication, checksum)
        self.assertEqual(promoted['attachments'], 1)
        self.assertEqual(promote(self.connection, store, self.source, self.listing, publication, checksum)['new_origins'], 0)
        enrolled = enroll(self.connection, store, self.source, self.listing, publication, checksum, digest(self.raw))
        self.assertEqual(enrolled['page_count'], 1)
        with self.connection.transaction():
            proof = self.connection.execute('SELECT discovery_evidence FROM public.dentro_iaia_listing_page WHERE scan_id=%s', (first['scan_id'],)).fetchone()[0]
            self.assertEqual(proof['task']['kind'], 'reviewed_direct_acquisition')
            self.assertNotIn('notice', proof)

    def test_wrong_url_type_digest_date_and_unqualified_inputs_fail(self):
        for field, value in [('url', 'https://pesquisa.in.gov.br/other'), ('requested_url', 'https://pesquisa.in.gov.br/other'),
                ('content_type', 'text/html'), ('sha256', '0' * 64), ('raw', self.raw + b'changed')]:
            def altered(url, allowed, deadline, *, max_bytes):
                receipt = self.fetcher(url, allowed, deadline, max_bytes=max_bytes)
                receipt[field] = value
                return receipt
            with self.subTest(field=field), self.assertRaises(ValueError):
                run(self.connection, self.source, self.listing, self.inputs, route_generation=1, fetcher=altered)
        for key, value in [('publication_date', '2025-08-01'), ('source_url', 'https://pesquisa.in.gov.br/wrong'), ('page_digest', '0' * 64)]:
            inputs = copy.deepcopy(self.inputs)
            inputs['direct']['policy']['reader'][key] = value
            if key == 'source_url':inputs['pages'] = [value]
            with self.subTest(key=key), self.assertRaises(ValueError):
                run(self.connection, self.source, self.listing, inputs, route_generation=1, fetcher=self.fetcher)
        self.assertEqual(eligible(self.connection, self.source, self.listing, 10), [])

    def test_revocation_during_fetch_fences_all_observation_writes(self):
        def withdrawn(url, allowed, deadline, *, max_bytes):
            receipt = self.fetcher(url, allowed, deadline, max_bytes=max_bytes)
            with connect() as other:revoke(other, self.source, self.listing, 1, 'test authority withdrawn')
            return receipt
        with self.assertRaises(StalePage):
            run(self.connection, self.source, self.listing, self.inputs, route_generation=1, fetcher=withdrawn)
        self.assertEqual(eligible(self.connection, self.source, self.listing, 10), [])

    def test_latest_overlapping_review_blocks_old_qualification(self):
        self.acquire()
        publication, checksum = self.selection()
        revised = copy.deepcopy(self.policy)
        revised['relationship']['act_scope'] += '; new reviewed scope'
        qualify(self.connection, revised, self.raw, self.text)
        with self.assertRaises(ValueError):load_version(self.connection, self.source, self.listing, publication, checksum)

    def test_latest_unresolved_directory_check_blocks_metadata(self):
        self.acquire()
        publication, checksum = self.selection()
        scope = self.policy['institution']['directory_scope_key']
        with self.connection.transaction(force_rollback=True):
            self.connection.execute('''INSERT INTO public.dentro_iaia_directory_check
                (scope_key,revision,document_digest,policy_digest,metadata,started_at,retrieved_at,outcome,issue)
                VALUES (%s,NULL,NULL,%s,'{}',clock_timestamp(),clock_timestamp()+interval '1 second','unresolved','direct test')''',
                (scope, self.policy['institution']['directory_policy_digest']))
            with self.assertRaises(ValueError):_resolve_metadata_locked(self.connection, self.source, self.listing, publication, checksum)
        self.assertEqual(resolve_metadata(self.connection, self.source, self.listing, publication, checksum).generation, 1)

    def test_late_sql_failure_rolls_back_checkpoint_and_resume_succeeds(self):
        self.connection.close()
        self.connection = FailCommit.connect(os.environ['DATABASE_DSN'], autocommit=True,
            password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip())
        with self.assertRaises(ConnectionError):self.acquire()
        with self.connection.transaction():
            scan, page, terminal = self.connection.execute('SELECT scan_id,next_page,terminal FROM public.dentro_iaia_listing_scan WHERE source_key=%s', (self.source,)).fetchone()
            self.assertEqual((page, terminal), (0, False))
            for table in ('listing_page', 'listing_item', 'discovery_candidate'):
                self.assertEqual(self.connection.execute(f'SELECT count(*) FROM public.dentro_iaia_{table} WHERE scan_id=%s', (scan,)).fetchone()[0], 0)
        self.connection.close();self.connection = connect()
        self.assertEqual(self.acquire()['pages'][0]['new_versions'], 1)

    def test_normal_c2_writer_serializes_with_current_direct_authority(self):
        revised = copy.deepcopy(self.policy)
        revised['relationship']['act_scope'] += '; concurrent review'
        started = threading.Event()
        application = 'direct-authority-writer-' + uuid4().hex
        def writer():
            with connect() as other:
                other.execute("SELECT set_config('application_name',%s,false)", (application,))
                started.set()
                return qualify(other, revised, self.raw, self.text)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.connection.transaction():
                authority(self.connection, self.inputs)
                pending = pool.submit(writer)
                self.assertTrue(started.wait(2))
                with connect() as observer:
                    waiting = None
                    for _ in range(200):
                        waiting = observer.execute('SELECT wait_event_type FROM pg_stat_activity WHERE application_name=%s', (application,)).fetchone()
                        if waiting == ('Lock',):break
                        time.sleep(.01)
                self.assertEqual(waiting, ('Lock',))
                self.assertFalse(pending.done())
            self.assertTrue(pending.result(timeout=5)['qualification_id'])
        with self.assertRaises(ValueError):self.acquire()

    def test_metadata_path_never_selects_pdf_bytes(self):
        self.acquire()
        publication, checksum = self.selection()
        with MetadataOnly.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as checked:
            self.assertEqual(resolve_metadata(checked, self.source, self.listing, publication, checksum).generation, 1)

    def test_foreign_direct_receipt_qualification_cannot_authorize_metadata(self):
        result = self.acquire()
        publication, checksum = self.selection()
        with self.connection.transaction(force_rollback=True):
            evidence = self.connection.execute('SELECT discovery_evidence FROM public.dentro_iaia_listing_page WHERE scan_id=%s', (result['scan_id'],)).fetchone()[0]
            evidence['qualification_id'] = '0' * 64
            self.connection.execute('UPDATE public.dentro_iaia_listing_page SET discovery_evidence=%s WHERE scan_id=%s', (Jsonb(evidence), result['scan_id']))
            with self.assertRaises(ValueError):_resolve_metadata_locked(self.connection, self.source, self.listing, publication, checksum)

    def test_review_committed_during_real_storage_io_fences_final_promotion(self):
        self.acquire()
        publication, checksum = self.selection()
        store = storage()
        original = store.ensure
        revised = copy.deepcopy(self.policy)
        revised['relationship']['act_scope'] += '; replacement during upload'
        def replace(raw):
            result = original(raw)
            with connect() as other:qualify(other, revised, self.raw, self.text)
            return result
        with patch.object(store, 'ensure', side_effect=replace), self.assertRaises(ValueError):
            promote(self.connection, store, self.source, self.listing, publication, checksum)
        with self.connection.transaction():
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_public_document_origin WHERE source_key=%s', (self.source,)).fetchone()[0], 0)

    def test_same_bytes_new_current_review_generation_reuses_material_origin_and_native_cache(self):
        self.acquire()
        publication, checksum = self.selection()
        store = storage()
        promote(self.connection, store, self.source, self.listing, publication, checksum)
        original = enroll(self.connection, store, self.source, self.listing, publication, checksum, digest(self.raw))
        self.assertEqual(work_one(self.connection, store, original['run_id'])['status'], 'checkpointed')
        revised = copy.deepcopy(self.policy)
        revised['relationship']['act_scope'] += '; refreshed exact review'
        fresh = qualify(self.connection, revised, self.raw, self.text)
        inputs = self.configuration(revised, fresh['qualification_id'], revision=2)
        self.assertEqual(recover(self.connection, self.source, self.listing, 1, inputs, '2025-07-31'), 2)
        self.assertEqual(recover(self.connection, self.source, self.listing, 1, inputs, '2025-07-31'), 2)
        result = run(self.connection, self.source, self.listing, inputs, route_generation=2, fetcher=self.fetcher)
        self.assertEqual(result['pages'][0]['new_versions'], 0)
        self.assertEqual(self.selection(), (publication, checksum))
        self.assertEqual(promote(self.connection, store, self.source, self.listing, publication, checksum)['new_origins'], 0)
        current = enroll(self.connection, store, self.source, self.listing, publication, checksum, digest(self.raw))
        def unexpected(raw, page):raise AssertionError('Unchanged qualified native page was re-extracted')
        result = work_one(self.connection, store, current['run_id'], extractor=unexpected)
        self.assertEqual((result['status'], result['cache_hit']), ('checkpointed', True))
        self.assertEqual(resolve_metadata(self.connection, self.source, self.listing, publication, checksum).generation, 2)

    def test_changed_bytes_same_url_wait_for_fresh_qualification_then_retain_both_versions(self):
        self.acquire()
        publication, checksum = self.selection()
        original = self.raw
        self.raw = original + b'\n% independently reviewed changed source bytes\n'
        inputs = copy.deepcopy(self.inputs)
        inputs['revision'] = 2
        with self.assertRaises(ValueError):
            run(self.connection, self.source, self.listing, inputs, route_generation=1, fetcher=self.fetcher)
        with self.connection.transaction():
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (self.source,)).fetchone()[0], 1)
        revised = copy.deepcopy(self.policy)
        revised['reader']['page_digest'] = digest(self.raw)
        fresh = qualify(self.connection, revised, self.raw, self.text)
        inputs = self.configuration(revised, fresh['qualification_id'], revision=3)
        self.assertEqual(recover(self.connection, self.source, self.listing, 1, inputs, '2025-07-31'), 2)
        result = run(self.connection, self.source, self.listing, inputs, route_generation=2, fetcher=self.fetcher)
        self.assertEqual(result['pages'][0]['new_versions'], 1)
        current_publication, current_digest = self.selection()
        self.assertEqual(current_publication, publication)
        self.assertNotEqual(current_digest, checksum)
        self.assertEqual(load_version(self.connection, self.source, self.listing, publication, current_digest).attachments[0].raw, self.raw)
        with self.connection.transaction():
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (self.source,)).fetchone()[0], 2)
            self.assertEqual(bytes(self.connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s', (digest(original),)).fetchone()[0]), original)


if __name__ == '__main__':
    unittest.main()
