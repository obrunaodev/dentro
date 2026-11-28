"""Real PG16/S3 qualification of the normal C-to-D public document handoff."""
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from urllib.parse import urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

import psycopg
from psycopg.types.json import Jsonb

from rebuild.blind.test_handoff import NOTICE, POLICY, ROOT, WINDOW, receipt
from rebuild.blind.handoff_capture import retained_fetcher
from rebuild.blind.handoff_week import retained_notices
from rebuild.listings.routes import register, revoke, recover
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.listings.store import StalePage
from rebuild.core.encoding import digest
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.storage.sigv4 import signature
from rebuild.evidence.cli import eligible
from rebuild.evidence.source import load_version
from rebuild.evidence.storage import PublicStorage, StorageError
from rebuild.evidence.store import promote, read_body

REPO = Path(__file__).resolve().parents[2]
AUTHORITY = {'authority_url': 'https://authority.gov.br/official', 'scope': 'Synthetic D1 source fixture',
             'link_text': 'Synthetic D1 source fixture', 'effective_from': '2026-01-01',
             'effective_until': '2026-12-31', 'adapter': 'handoff-v1'}


def storage():
    """Use the test runner's explicit operator public-only endpoint and credential."""
    return PublicStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                         endpoint=os.environ['S3_PUBLIC_ENDPOINT'], bucket=os.environ['S3_PUBLIC_BUCKET'])


def replay_official_emater(connection, listing):
    """Discover the retained official attachment in a new isolated source scope."""
    policy = json.loads((REPO / 'rebuild/blind/handoff_sources.json').read_bytes())
    acquisition = REPO / 'docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition'
    notice = next(row for row in retained_notices(acquisition, policy) if 'www.emater.mg.gov.br' in row['text'])
    inputs = {'adapter': 'handoff-v1', 'revision': 1, 'pages': ['https://www.emater.mg.gov.br/'],
              'handoff': {'notice': notice, 'policy': policy, 'window': list(WINDOW)}}
    source = 'd1-official-emater-' + uuid4().hex
    authority = {**AUTHORITY, 'authority_url': notice['url'], 'scope': 'EMATER', 'link_text': 'EMATER'}
    register(connection, source, listing, authority, inputs)
    result = run(connection, source, listing, inputs, route_generation=1,
                 fetcher=retained_fetcher(REPO / 'rebuild/blind/fixtures/emater-handoff'))
    return source, result


class FailOriginInsert(psycopg.Connection):
    """Inject failure at the actual PostgreSQL I/O boundary after an origin insert."""
    def execute(self, query, *args, **kwargs):
        cursor = super().execute(query, *args, **kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_public_document_origin'):
            raise ConnectionError('Synthetic PostgreSQL interruption after origin insert')
        return cursor


class EvidenceRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connect() as connection:
            migrations = load_migrations(REPO / 'rebuild/migrations/iaia')
            apply(connection, 'iaia', migrations)
            assert apply(connection, 'iaia', migrations) == 0

    def setUp(self):
        self.connection, self.storage = connect(), storage()
        self.source, self.listing = 'd1-synthetic-' + uuid4().hex, 'notice-to-files'
        self.raw = b'%PDF-1.4\nSynthetic two-act document ' + uuid4().hex.encode()
        self.inputs = {'adapter': 'handoff-v1', 'revision': 1, 'pages': [ROOT],
                       'handoff': {'notice': copy.deepcopy(NOTICE), 'policy': copy.deepcopy(POLICY), 'window': list(WINDOW)}}
        register(self.connection, self.source, self.listing, AUTHORITY, self.inputs)

    def tearDown(self):
        self.connection.close()

    def discover(self, *, raw=None, revision=1, mirrors=True):
        body = self.raw if raw is None else raw
        pages = {ROOT: '<a href="edicao">Concurso Público 007/2026</a>',
                 ROOT + 'edicao': '<li>10/11/2026 <a href="a.pdf">A</a></li>'
                    + ('<li>11/11/2026 <a href="mirror.pdf">Mirror</a></li>' if mirrors else ''),
                 ROOT + 'a.pdf': body, ROOT + 'mirror.pdf': body}
        def fetcher(url, allowed, deadline, *, max_bytes):
            value = pages[url]
            return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')
        result = run(self.connection, self.source, self.listing, {**self.inputs, 'revision': revision},
                     route_generation=1, fetcher=fetcher)
        self.assertTrue(result['terminal'])
        return eligible(self.connection, self.source, self.listing, 100)

    def counts(self):
        return self.connection.execute('''SELECT count(*),count(DISTINCT content_digest)
            FROM public.dentro_iaia_public_document_origin WHERE source_key=%s''', (self.source,)).fetchone()

    def publish(self, version):
        return promote(self.connection, self.storage, self.source, self.listing, *version)

    def logical_keys(self, checksum):
        endpoint = urlsplit(os.environ['S3_PUBLIC_ENDPOINT'])
        path, query = '/' + self.storage.bucket, 'list-type=2&max-keys=10&prefix=sha256%2F' + checksum
        credential = json.loads(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']).read_text())
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        headers = signature('GET', path, query, b'', credential, stamp, authority=endpoint.netloc)
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=5)
        try:
            connection.request('GET', path + '?' + query, headers=headers)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            listing = ET.fromstring(response.read(65536))
            self.assertEqual(listing.findtext('{*}IsTruncated'), 'false')
            return [(node.findtext('{*}Key'), int(node.findtext('{*}Size'))) for node in listing.findall('{*}Contents')]
        finally:
            connection.close()

    def replace_and_reacquire(self, raw=None):
        new_root = ROOT + 'moved'
        replacement = copy.deepcopy(self.inputs)
        replacement.update(revision=2, pages=[new_root])
        replacement['handoff']['notice']['text'] = NOTICE['text'].replace(ROOT, new_root)
        root_body = '<a href="edicao">Concurso Público 007/2026</a>'
        authority = f'<a href="{new_root}">{AUTHORITY["link_text"]}</a>'.encode()
        generation = recover(self.connection, self.source, self.listing, 1, replacement, '2026-11-17',
            fetcher=lambda url, deadline: authority if url == AUTHORITY['authority_url'] else root_body.encode())
        def fetcher(url, allowed, deadline, *, max_bytes):
            value = root_body if url == new_root else ('<li>10/11/2026 <a href="a.pdf">A</a></li>'
                if url == ROOT + 'edicao' else self.raw if raw is None else raw)
            return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')
        result = run(self.connection, self.source, self.listing, replacement,
                     route_generation=generation, fetcher=fetcher)
        self.assertEqual(generation, 2)
        self.assertEqual(sum(page['new_versions'] for page in result['pages']), 0 if raw is None else 1)
        return result

    def test_a_mirrors_coalesce_one_body_and_keep_two_c_origins(self):
        versions = self.discover()
        results = [self.publish(version) for version in versions]
        self.assertEqual((sum(r['new_bodies'] for r in results), sum(r['new_origins'] for r in results)), (1, 2))
        self.assertEqual(self.counts(), (2, 1))
        self.assertEqual(read_body(self.connection, self.storage, digest(self.raw)), self.raw)
        self.assertEqual(self.logical_keys(digest(self.raw)), [('sha256/' + digest(self.raw), len(self.raw))])
        rows = self.connection.execute('''SELECT source_url,final_url,route_generation FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s ORDER BY source_url''', (self.source,)).fetchall()
        self.assertEqual(rows, [(ROOT + 'a.pdf', ROOT + 'a.pdf', 1), (ROOT + 'mirror.pdf', ROOT + 'mirror.pdf', 1)])
        self.assertEqual(self.connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s',
                                                (digest(self.raw),)).fetchone()[0], self.raw)

    def test_b_same_url_changed_bytes_retains_both_material_versions(self):
        first = self.discover(mirrors=False)
        self.publish(first[0])
        changed = self.raw + b'\nOfficial correction (synthetic)'
        versions = self.discover(raw=changed, revision=2, mirrors=False)
        for version in versions:
            self.publish(version)
        self.assertEqual(self.counts(), (2, 2))
        self.assertEqual(read_body(self.connection, self.storage, digest(self.raw)), self.raw)
        self.assertEqual(read_body(self.connection, self.storage, digest(changed)), changed)
        self.assertEqual(self.connection.execute('''SELECT count(DISTINCT source_url),count(DISTINCT item_digest)
            FROM public.dentro_iaia_public_document_origin WHERE source_key=%s''', (self.source,)).fetchone(), (1, 2))

    def test_c_replay_does_not_create_new_body_origin_or_version(self):
        versions = self.discover()
        for version in versions:
            self.publish(version)
        before = self.counts()
        self.assertEqual(self.discover(revision=2), versions)
        for version in versions:
            self.assertEqual((self.publish(version)['new_bodies'], self.publish(version)['new_origins']), (0, 0))
        self.assertEqual(self.counts(), before)

    def test_d_concurrent_mirrors_commit_one_logical_body(self):
        versions = self.discover()
        def worker(version):
            with connect() as connection:
                return promote(connection, storage(), self.source, self.listing, *version)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, versions))
        self.assertEqual(sum(result['new_bodies'] for result in results), 1)
        self.assertEqual(sum(result['new_origins'] for result in results), 2)
        self.assertEqual(self.counts(), (2, 1))
        self.assertEqual(self.storage.read(digest(self.raw)), self.raw)
        self.assertEqual(self.logical_keys(digest(self.raw)), [('sha256/' + digest(self.raw), len(self.raw))])

    def test_e_pg_failure_leaves_no_committed_pointer_and_retry_reuses_object(self):
        version = self.discover(mirrors=False)[0]
        with FailOriginInsert.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(ConnectionError):
                promote(connection, self.storage, self.source, self.listing, *version)
        self.assertEqual(self.counts(), (0, 0))
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_public_document_body WHERE content_digest=%s', (digest(self.raw),)).fetchone())
        self.assertEqual(self.storage.read(digest(self.raw)), self.raw)
        self.assertEqual(self.publish(version)['new_origins'], 1)

    def test_f_route_revocation_after_s3_write_prevents_pointer_commit(self):
        version = self.discover(mirrors=False)[0]
        verified, release = threading.Event(), threading.Event()
        class PausedStorage(PublicStorage):
            def ensure(client, raw):
                result = super().ensure(raw)
                verified.set()
                if not release.wait(8):
                    raise TimeoutError('Synthetic delayed object verification')
                return result
        client = PausedStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                               endpoint=os.environ['S3_PUBLIC_ENDPOINT'], bucket=os.environ['S3_PUBLIC_BUCKET'])
        def worker():
            with connect() as connection:
                return promote(connection, client, self.source, self.listing, *version)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(verified.wait(8))
            revoke(self.connection, self.source, self.listing, 1, 'Synthetic D1 in-flight route revocation')
            release.set()
            with self.assertRaises(StalePage):
                pending.result(timeout=8)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.storage.read(digest(self.raw)), self.raw)

    def test_g_candidate_hash_without_matching_receipt_cannot_publish(self):
        version = self.discover(mirrors=False)[0]
        loaded = load_version(self.connection, self.source, self.listing, *version)
        row = self.connection.execute('SELECT document FROM public.dentro_iaia_discovery_candidate WHERE scan_id=%s AND publication_id=%s',
                                      (loaded.scan_id, version[0])).fetchone()[0]
        changed = copy.deepcopy(row)
        changed['attachments'][0]['sha256'] = '0'*64
        try:
            self.connection.execute('UPDATE public.dentro_iaia_discovery_candidate SET document=%s WHERE scan_id=%s AND publication_id=%s',
                                    (Jsonb(changed), loaded.scan_id, version[0]))
            with self.assertRaises(ValueError):
                self.publish(version)
            self.assertEqual(self.counts(), (0, 0))
            self.assertIsNone(self.storage.read(digest(self.raw)))
        finally:
            self.connection.execute('UPDATE public.dentro_iaia_discovery_candidate SET document=%s WHERE scan_id=%s AND publication_id=%s',
                                    (Jsonb(row), loaded.scan_id, version[0]))

    def test_h_every_reader_rehashes_actual_s3_bytes_and_refuses_overwrite(self):
        version = self.discover(mirrors=False)[0]
        self.publish(version)
        checksum = digest(self.raw)
        try:
            self.assertEqual(self.storage._request('PUT', checksum, b'%PDF-1.4 externally corrupted')[0], 200)
            with self.assertRaises(StorageError):
                read_body(self.connection, self.storage, checksum)
            with self.assertRaises(StorageError):
                self.publish(version)
            self.assertEqual(self.counts(), (1, 1))
        finally:
            self.storage._request('PUT', checksum, self.raw)
        self.assertEqual(read_body(self.connection, self.storage, checksum), self.raw)

    def test_i_partial_s3_put_has_no_pointer_and_full_retry_recovers(self):
        version = self.discover(mirrors=False)[0]
        case = self
        class InterruptedStorage(PublicStorage):
            def _request(client, method, checksum, raw=b''):
                if method == 'PUT':
                    case.interrupt_put(raw)
                    raise ConnectionError('Synthetic transfer connection cut after a signed prefix')
                return super()._request(method, checksum, raw)
        client = InterruptedStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                                    endpoint=os.environ['S3_PUBLIC_ENDPOINT'], bucket=os.environ['S3_PUBLIC_BUCKET'])
        with self.assertRaises(ConnectionError):
            promote(self.connection, client, self.source, self.listing, *version)
        self.assertIsNone(self.storage.read(digest(self.raw)))
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.publish(version)['new_origins'], 1)
        self.assertEqual(read_body(self.connection, self.storage, digest(self.raw)), self.raw)

    def interrupt_put(self, raw):
        credential = json.loads(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']).read_text())
        checksum = digest(raw)
        endpoint = urlsplit(os.environ['S3_PUBLIC_ENDPOINT'])
        path = f'/{self.storage.bucket}/sha256/{checksum}'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        headers = signature('PUT', path, '', raw, credential, stamp,
                            {'content-length': str(len(raw))}, authority=endpoint.netloc)
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=5)
        try:
            connection.putrequest('PUT', path, skip_host=True)
            for key, value in headers.items():
                connection.putheader(key, value)
            connection.endheaders()
            connection.send(raw[:10])
            connection.sock.shutdown(1)
            response = connection.getresponse()
            self.assertNotIn(response.status, (200, 201, 204))
            response.read(65536)
        finally:
            connection.close()

    def test_j_normal_official_emater_c_pipeline_has_one_acquired_pdf(self):
        source, result = replay_official_emater(self.connection, self.listing)
        self.assertEqual((result['documents'], result['acquired_documents'], result['deferred_tasks']), (3, 1, 3))
        versions = eligible(self.connection, source, self.listing, 100)
        self.assertEqual(len(versions), 1)
        loaded = load_version(self.connection, source, self.listing, *versions[0])
        promoted = promote(self.connection, self.storage, source, self.listing, *versions[0])
        self.assertEqual(promoted['new_origins'], 1)
        self.assertEqual(loaded.attachments[0].content_digest, '3fcd7803952788bec8607c7408419e31f45abe7d1e2e1ad59953b55a37b905f6')
        self.assertEqual(read_body(self.connection, self.storage, loaded.attachments[0].content_digest), loaded.attachments[0].raw)

    def test_k_first_promotion_uses_current_reacquisition_not_first_scan(self):
        version = self.discover(mirrors=False)[0]
        original = load_version(self.connection, self.source, self.listing, *version)
        self.replace_and_reacquire()
        current = load_version(self.connection, self.source, self.listing, *version)
        self.assertEqual(current.generation, 2)
        self.assertNotEqual(current.scan_id, original.scan_id)
        result = self.publish(version)
        self.assertEqual((result['new_bodies'], result['new_origins']), (1, 1))
        self.assertEqual(self.connection.execute('''SELECT receipt_scan_id,route_generation FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s''', (self.source,)).fetchone(), (current.scan_id, 2))

    def test_l_reacquisition_preserves_first_origin_but_resolves_new_authority(self):
        version = self.discover(mirrors=False)[0]
        self.publish(version)
        before = self.connection.execute('SELECT * FROM public.dentro_iaia_public_document_origin WHERE source_key=%s', (self.source,)).fetchall()
        self.replace_and_reacquire()
        current = load_version(self.connection, self.source, self.listing, *version)
        self.assertEqual(current.generation, 2)
        result = self.publish(version)
        self.assertEqual((result['new_bodies'], result['new_origins']), (0, 0))
        self.assertEqual(self.connection.execute('SELECT * FROM public.dentro_iaia_public_document_origin WHERE source_key=%s', (self.source,)).fetchall(), before)
        self.assertEqual(read_body(self.connection, self.storage, digest(self.raw)), self.raw)

    def test_m_replacement_and_reacquisition_still_fence_old_inflight_promotion(self):
        version = self.discover(mirrors=False)[0]
        verified, release = threading.Event(), threading.Event()
        class PausedStorage(PublicStorage):
            def ensure(client, raw):
                result = super().ensure(raw)
                verified.set()
                if not release.wait(8):
                    raise TimeoutError('Synthetic delayed object verification')
                return result
        client = PausedStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                               endpoint=os.environ['S3_PUBLIC_ENDPOINT'], bucket=os.environ['S3_PUBLIC_BUCKET'])
        def worker():
            with connect() as connection:
                return promote(connection, client, self.source, self.listing, *version)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(verified.wait(8))
            self.replace_and_reacquire()
            release.set()
            with self.assertRaises(StalePage):
                pending.result(timeout=8)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.publish(version)['route_generation'], 2)

    def test_n_normal_cli_after_replacement_and_changed_bytes_skips_old_material(self):
        old = self.discover(mirrors=False)[0]
        self.publish(old)
        first_origin = self.connection.execute('SELECT * FROM public.dentro_iaia_public_document_origin WHERE source_key=%s', (self.source,)).fetchall()
        changed = self.raw + b'\nSynthetic official replacement bytes'
        self.replace_and_reacquire(raw=changed)
        current = eligible(self.connection, self.source, self.listing, 100)
        self.assertEqual(len(current), 1)
        self.assertNotEqual(current[0], old)
        for new_bodies in (1, 0):
            result = subprocess.run([sys.executable, '-m', 'rebuild.evidence.cli', '--source', self.source,
                                     '--listing', self.listing], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(output['promoted_versions'], 1)
            self.assertEqual(output['results'][0]['new_bodies'], new_bodies)
            self.assertEqual(output['results'][0]['route_generation'], 2)
        with self.assertRaises(StalePage):
            load_version(self.connection, self.source, self.listing, *old)
        self.assertEqual(self.counts(), (2, 2))
        retained = self.connection.execute('SELECT * FROM public.dentro_iaia_public_document_origin WHERE source_key=%s AND content_digest=%s',
                                          (self.source, digest(self.raw))).fetchall()
        self.assertEqual(retained, first_origin)
        self.assertEqual(read_body(self.connection, self.storage, digest(self.raw)), self.raw)
        self.assertEqual(read_body(self.connection, self.storage, digest(changed)), changed)


if __name__ == '__main__':
    unittest.main()
