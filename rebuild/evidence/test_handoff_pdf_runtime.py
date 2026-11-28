"""PostgreSQL, S3 and native qualification of bounded streamed handoff fixtures."""

from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.blind.handoff_pdf_limits import HTML_BYTES
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.test_handoff import NOTICE, POLICY, ROOT, WINDOW, receipt
from rebuild.extraction.queue import enroll
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest
from rebuild.listings.routes import register, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.listings.store import StalePage
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.evidence.cli import eligible
from rebuild.evidence.source import resolve_metadata
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES
from rebuild.evidence.storage import PublicStorage, StorageError
from rebuild.evidence.store import _promote_object_receipts, promote
from rebuild.evidence.test_runtime import AUTHORITY, REPO


def pdf_with_padding(size=4 * 1024 * 1024):
    content = b'BT /F1 12 Tf 30 50 Td (Synthetic official attachment) Tj ET'
    padding = b'<< /Length ' + str(size).encode() + b' >>\nstream\n' + b'x' * size + b'\nendstream'
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
               b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', padding]
    raw, offsets = b'%PDF-1.4\n% Synthetic large handoff ' + uuid4().hex.encode() + b'\n', []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(raw))
        raw += f'{index} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(raw)
    count = len(objects) + 1
    raw += f'xref\n0 {count}\n0000000000 65535 f \n'.encode() + b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets)
    return raw + f'trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


class HTTPReply(BytesIO):
    status, length = 200, None

    def __init__(self, raw, media):
        super().__init__(raw)
        self.headers = {'Content-Type': media, 'Content-Length': str(len(raw))}

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class FailureAfterReceipt(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        result = super().execute(query, *args, **kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_listing_page') and args[0][-1] is not None:
            raise ConnectionError('Test-only SQL I/O failure before checkpoint commit')
        return result


class ObservedStorage(PublicStorage):
    def __init__(self, *, lose_put_ack=False, after_verify=None):
        super().__init__(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']), endpoint=os.environ['S3_PUBLIC_ENDPOINT'],
                         bucket=os.environ['S3_PUBLIC_BUCKET'])
        self.puts = 0
        self.lose_put_ack = lose_put_ack
        self.after_verify = after_verify

    def _request(self, method, checksum, raw=b'', **kwargs):
        result = super()._request(method, checksum, raw, **kwargs)
        if method == 'PUT' and kwargs.get('spool') is not None:
            self.puts += 1
            if self.lose_put_ack:
                raise ConnectionError('Test-only loss of the committed S3 response')
        return result

    def ensure_spooled(self, spool, *, deadline=None):
        result = super().ensure_spooled(spool, deadline=deadline)
        if self.after_verify is not None:
            self.after_verify()
        return result


class ObjectBackedHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connect() as connection:
            apply(connection, 'iaia', load_migrations(REPO/'rebuild/migrations/iaia'))

    def setUp(self):
        self.connection = connect()
        self.addCleanup(self.connection.close)
        self.source, self.listing = 'dx-handoff-' + uuid4().hex, 'files'
        self.inputs = {'adapter': 'handoff-v1', 'revision': 1, 'pages': [ROOT],
                       'handoff': {'notice': NOTICE, 'policy': POLICY, 'window': list(WINDOW)}}
        register(self.connection, self.source, self.listing, AUTHORITY, self.inputs)
        self.raw = pdf_with_padding()
        self.checksum = digest(self.raw)
        self.requests = []

    def fixture_fetch(self, extra=None, *, streamed=False):
        pages = {ROOT: '<a href="edicao">Concurso Público 007/2026</a>',
                 ROOT + 'edicao': '<li>10/11/2026 <a href="large.pdf">Official fixture</a></li>',
                 ROOT + 'large.pdf': self.raw}
        if extra is not None:
            pages[ROOT + 'edicao'] += '<li>10/11/2026 <a href="over.pdf">Oversized fixture</a></li>'
            pages[ROOT + 'over.pdf'] = extra

        def fetch(url, allowed, deadline, *, max_bytes, stream_pdf=None, redirects='scoped'):
            self.requests.append((url, max_bytes))
            value = pages[url]
            if not streamed:
                return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')

            class LocalConnection:
                def __init__(self, hostname, *, timeout):
                    if hostname != 'orgao.gov.br':
                        raise AssertionError('Fixture transport attempted a different publisher')
                def request(self, method, path, **kwargs):
                    if method != 'GET' or not url.endswith(path):
                        raise AssertionError('Fixture transport attempted a different request')
                def getresponse(self):
                    raw = value if isinstance(value, bytes) else value.encode()
                    return HTTPReply(raw, 'application/pdf' if isinstance(value, bytes) else 'text/html')
                def close(self):
                    pass

            return scoped_fetcher(POLICY, connection_factory=LocalConnection)(
                url, allowed, deadline, max_bytes=max_bytes,
                stream_pdf=max_bytes > HTML_BYTES if stream_pdf is None else stream_pdf, redirects=redirects)

        return fetch

    def discover(self, storage, fetch, *, connection=None, retry_deferred=False):
        connection = self.connection if connection is None else connection
        options = {} if fetch is None else {'fetcher': fetch}
        return run(connection, self.source, self.listing, self.inputs, route_generation=1,
                   public_storage=storage, retry_deferred=retry_deferred, **options)

    def metadata_counts(self):
        return self.connection.execute('''SELECT
            (SELECT count(*) FROM public.dentro_iaia_institution_document WHERE document_digest=%s),
            (SELECT count(*) FROM public.dentro_iaia_public_document_body WHERE content_digest=%s),
            (SELECT count(*) FROM public.dentro_iaia_listing_page WHERE public_body_digest=%s)''',
            (self.checksum, self.checksum, self.checksum)).fetchone()

    def test_stream_after_lost_s3_ack_reuses_c_receipt_and_reaches_native(self):
        storage = ObservedStorage(lose_put_ack=True)
        oversized = b'%PDF-' + b'x' * (MAX_PUBLIC_PDF_BYTES - 4)
        fetch = self.fixture_fetch(oversized, streamed=True)
        result = self.discover(storage, fetch)
        self.assertEqual((result['acquired_documents'], result['deferred_tasks']), (1, 1))
        self.assertEqual([cap for _, cap in self.requests], [HTML_BYTES, HTML_BYTES, MAX_PUBLIC_PDF_BYTES, MAX_PUBLIC_PDF_BYTES])
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 1, 1), 1))
        rejected = self.connection.execute('''SELECT discovery_evidence->'failure' FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s AND source_url=%s''', (result['scan_id'], ROOT + 'over.pdf')).fetchone()[0]
        self.assertEqual((rejected['code'], rejected['limit_bytes'], rejected['advertised_bytes']),
                         ('response_byte_limit', MAX_PUBLIC_PDF_BYTES, MAX_PUBLIC_PDF_BYTES + 1))
        self.assertEqual(self.discover(storage, fetch)['requests'], 0)
        publication, material = eligible(self.connection, self.source, self.listing, 10)[0]
        proof = resolve_metadata(self.connection, self.source, self.listing, publication, material).attachments[0]
        self.assertEqual((proof.content_digest, proof.object_receipt), (self.checksum, (storage.bucket, len(self.raw))))
        for origins in (1, 0):
            promoted = promote(self.connection, storage, self.source, self.listing, publication, material)
            self.assertEqual((promoted['new_bodies'], promoted['new_origins']), (0, origins))
        enrolled = enroll(self.connection, storage, self.source, self.listing, publication, material, self.checksum)
        self.assertEqual(work_one(self.connection, storage, enrolled['run_id'], page=1)['status'], 'checkpointed')
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 1, 1), 1))

    def test_sql_checkpoint_failure_retains_identical_object_for_one_retry(self):
        storage, fetch = ObservedStorage(), self.fixture_fetch()
        with FailureAfterReceipt.connect(os.environ['DATABASE_DSN'], autocommit=True,
                                            password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as failure:
            with self.assertRaisesRegex(ConnectionError, 'before checkpoint commit'):
                self.discover(storage, fetch, connection=failure)
        self.assertEqual(self.metadata_counts(), (0, 0, 0))
        self.assertTrue(storage.verify(self.checksum, len(self.raw)))
        self.assertEqual(self.discover(storage, fetch)['requests'], 1)
        self.assertEqual(self.discover(storage, fetch)['requests'], 0)
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 1, 1), 1))

    def test_reviewed_large_pdf_and_oversized_retry_keep_distinct_receipts(self):
        self.raw = pdf_with_padding(19 * 1024 * 1024)
        self.checksum = digest(self.raw)
        storage = ObservedStorage()
        oversized = b'%PDF-' + b'x' * (MAX_REVIEWED_PDF_BYTES - 4)
        fetch = self.fixture_fetch(oversized, streamed=True)
        self.assertEqual(self.discover(storage, fetch)['pending_tasks'], 1)
        legacy = self.discover(storage, fetch)
        self.assertEqual((legacy['deferred_tasks'], self.metadata_counts()), (2, (0, 0, 0)))
        with patch('rebuild.blind.durable.scoped_fetcher', return_value=fetch):
            first = self.discover(storage, None, retry_deferred=True)
            second = self.discover(storage, None)
            idle = self.discover(storage, None)
            retry = self.discover(storage, None, retry_deferred=True)
        self.assertEqual(first['scan_id'], legacy['scan_id'])
        self.assertEqual((first['acquired_documents'], first['pending_tasks']), (1, 1))
        self.assertEqual((second['deferred_tasks'], idle['requests'], retry['deferred_tasks']), (1, 0, 1))
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 1, 1), 1))
        failed = self.connection.execute('''SELECT discovery_evidence->'failure',public_body_digest
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND source_url=%s ORDER BY page_number''',
            (first['scan_id'], ROOT + 'over.pdf')).fetchall()
        self.assertEqual([(item['code'], item['limit_bytes'], item['advertised_bytes'], item['retry']['attempts'], body)
                          for item, body in failed],
                         [('response_byte_limit', limit, MAX_REVIEWED_PDF_BYTES + 1, attempt, None)
                          for attempt, limit in enumerate([MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES,
                                                          MAX_REVIEWED_PDF_BYTES], start=1)])
        publication, material = eligible(self.connection, self.source, self.listing, 10)[0]
        proof = resolve_metadata(self.connection, self.source, self.listing, publication, material).attachments[0]
        self.assertEqual((proof.source_url, proof.final_url, proof.object_receipt),
                         (ROOT + 'large.pdf', ROOT + 'large.pdf', (storage.bucket, len(self.raw))))
        for origins in (1, 0):
            promoted = promote(self.connection, storage, self.source, self.listing, publication, material)
            self.assertEqual((promoted['new_bodies'], promoted['new_origins']), (0, origins))

    def test_revoked_route_after_verification_does_not_commit_and_mismatch_is_not_replaced(self):
        storage = ObservedStorage(after_verify=lambda: revoke(self.connection, self.source, self.listing, 1, 'Synthetic DX source revocation'))
        fetch = self.fixture_fetch()
        # The configured signature authenticates the wrong bytes; the content-addressed read must still reject them.
        self.assertEqual(storage._request('PUT', self.checksum, b'%PDF- wrong digest')[0], 200)
        with self.assertRaisesRegex(StorageError, 'digest|byte bounds'):
            self.discover(storage, fetch)
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 0, 0), 0))
        # Independently exercise a fresh valid transfer and the later route fence.
        self.raw = pdf_with_padding(64 * 1024)
        self.checksum = digest(self.raw)
        with self.assertRaises(StalePage):
            self.discover(storage, self.fixture_fetch())
        self.assertTrue(storage.verify(self.checksum, len(self.raw)))
        self.assertEqual((self.metadata_counts(), storage.puts), ((0, 0, 0), 1))

    def test_promotion_charges_the_batch_before_starting_the_third_object_read(self):
        calls = []

        def verify(checksum, size):
            calls.append((checksum, size))
            return True

        storage = SimpleNamespace(bucket='fixture-public', verify=verify)
        attachments = [SimpleNamespace(content_digest=letter * 64, object_receipt=(storage.bucket, MAX_PUBLIC_PDF_BYTES))
                       for letter in ('a', 'b', 'c')]
        with self.assertRaisesRegex(ValueError, 'batch exceeds'):
            _promote_object_receipts(self.connection, storage, SimpleNamespace(attachments=attachments))
        self.assertEqual(calls, [('a' * 64, MAX_PUBLIC_PDF_BYTES), ('b' * 64, MAX_PUBLIC_PDF_BYTES)])
