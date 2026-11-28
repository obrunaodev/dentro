"""Exercise the private browser API against disposable real PG16 and SeaweedFS authorities."""
from datetime import datetime, timezone
from hashlib import sha256
import http.client
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import time
from types import SimpleNamespace
import unittest
import uuid

import psycopg
from rebuild.catalog.database import connect
from rebuild.catalog.wire import ACK
from rebuild.delivery.contract import ContractError, load_wire

from rebuild.storage.verify import HOST, signature

from rebuild.accounts import private_authority, private_delivery, private_ingest_receiver, private_transport, store
from rebuild.accounts.account_erasure import request_account_erasure

API = '/api/private/uploads'
ORIGIN = 'https://localhost:18364'


def s3_request(method, path, credential, body=b''):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    headers = signature(method, path, '', body, credential, stamp)
    connection = http.client.HTTPConnection(HOST, timeout=5)
    try:
        connection.request(method, path, body, headers)
        with connection.getresponse() as response:
            return response.status, response.read(300_000)
    finally:
        connection.close()


class Browser:
    def __init__(self, host, ca, login, password):
        self.host, self.ctx = host, ssl.create_default_context(cafile=ca)
        self.cookie = self.csrf = None
        status, body, headers = self.request('POST', '/api/auth/login', {'login': login, 'password': password})
        if status != 200:
            raise AssertionError(('login', status, body))
        self.cookie = headers['set-cookie'].split(';', 1)[0]
        self.csrf = json.loads(body)['csrf_token']

    def request(self, method, path, body=None, *, csrf=True, content_type='application/json'):
        connection = http.client.HTTPSConnection(self.host, 8000, timeout=30, context=self.ctx)
        headers = {'Origin': ORIGIN, 'Content-Type': content_type}
        if self.cookie is not None:
            headers['Cookie'] = self.cookie
        if csrf and self.csrf is not None:
            headers['X-CSRF-Token'] = self.csrf
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        try:
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def interrupt(self, path, data):
        connection = http.client.HTTPSConnection(self.host, 8000, timeout=10, context=self.ctx)
        try:
            connection.putrequest('PUT', path)
            for name, value in {'Origin': ORIGIN, 'Content-Type': 'application/pdf', 'Content-Length': str(len(data)),
                                'Cookie': self.cookie, 'X-CSRF-Token': self.csrf}.items():
                connection.putheader(name, value)
            connection.endheaders(data[:512])
        finally:
            connection.close()


class PrivateUploadRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('RUN_PRIVATE_UPLOAD_PROOF') != 'yes':
            raise unittest.SkipTest('Requires the isolated TLS private upload runtime')
        match = re.fullmatch(r'host=(dentro-rebuild-b11-f4ready[a-z0-9-]*)-vps-db-1 port=5432 '
                             r'dbname=dentro_vps user=dentro_vps_app', os.environ['DATABASE_DSN'])
        if match is None:
            raise RuntimeError('Private upload proof requires its disposable database project')
        cls.iaia_host = match[1] + '-iaia-db-1'
        cls.vps_host, cls.iaia_api = 'dentro-f4ready-vps', 'dentro-f4ready-iaia'
        cls.ca = os.environ['PRIVATE_TRANSFER_CA_FILE']
        cls.fixture = (Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/dou_20260601_s3_p162.pdf').read_bytes()
        cls.s3_private = json.loads(Path(os.environ['PRIVATE_STORAGE_PROOF_CREDENTIAL']).read_text())
        cls.s3_public = json.loads(Path(os.environ['PUBLIC_STORAGE_PROOF_CREDENTIAL']).read_text())

    @classmethod
    def iaia(cls):
        return psycopg.connect(host=cls.iaia_host, port=5432, dbname='dentro_iaia', user='dentro_iaia_app',
                               password=Path(os.environ['IAIA_DATABASE_PASSWORD_FILE']).read_text().strip(), connect_timeout=3)

    def account(self):
        name, password = 'proof-' + secrets.token_hex(8), secrets.token_hex(20)
        with connect('vps') as connection:
            owner = store.create_account(connection, name, password, 'Private upload fixture')
        return owner, Browser(self.vps_host, self.ca, name, password)

    def begin(self, browser, data):
        body = {'request_id': str(uuid.uuid4()), 'filename': 'Edital oficial.pdf', 'byte_count': len(data),
                'sha256': sha256(data).hexdigest()}
        first = browser.request('POST', API, body)
        repeated = browser.request('POST', API, body)
        self.assertEqual((first[:2], repeated[:2]), ((200, first[1]), (200, first[1])))
        result = json.loads(first[1])
        self.assertEqual((result['id'], result['status']), (body['request_id'], 'pending'))
        return result['id']

    def await_true(self, predicate, message):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            if result := predicate():
                return result
            time.sleep(0.35)
        self.fail(message)

    def ready(self, browser, upload_id):
        def lookup():
            status, raw, _ = browser.request('GET', API)
            self.assertEqual(status, 200)
            uploads = {entry['id']: entry['status'] for entry in json.loads(raw)['uploads']}
            return uploads.get(upload_id) == 'ready'
        self.await_true(lookup, 'Private upload did not become ready')

    def _upload(self, browser, data, *, expected='processing'):
        upload_id = self.begin(browser, data)
        status, raw, _ = browser.request('PUT', f'{API}/{upload_id}/content', data, content_type='application/pdf')
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)['status'], expected)
        return upload_id

    def _scope(self, owner, upload_id):
        with self.iaia() as connection:
            return connection.execute('''SELECT storage_key,content_digest,command_id
                FROM dentro_iaia_upload_stage JOIN dentro_iaia_private_ingest_intent
                USING (owner_id,object_id,generation,authorization_revision,content_digest,byte_count)
                WHERE owner_id=%s AND object_id=%s''', (owner, upload_id)).fetchone()

    def _replay(self, command_id):
        with connect('vps') as connection:
            envelope, receipt = connection.execute('''SELECT envelope,ack FROM dentro_app_command_outbox
                WHERE message_id=%s''', (command_id,)).fetchone()
        self.assertIsNotNone(receipt)
        original = load_wire(envelope)
        raw = private_ingest_receiver.signed_delivery(original, self.key('vps-command'))
        peer = private_transport.Peer(f'https://{self.iaia_api}:8000', ca_file=self.ca)
        response = peer.post(private_ingest_receiver.PATH, raw)
        self.assertEqual(private_transport.verify(private_ingest_receiver.PATH, response, ACK,
                                                  self.key('iaia-reply'), request=raw), receipt)
        with self.assertRaises(store.Denied):
            private_transport.verify(private_ingest_receiver.PATH, response, ACK, self.key('vps-reply'), request=raw)
        with self.assertRaises(store.Denied):
            private_transport.verify(private_ingest_receiver.PATH, response, ACK, self.key('iaia-reply'), request=b'other')
        wrong = {**receipt, 'sequence': receipt['sequence'] + 1}
        wrongly_bound = private_transport.sign(private_ingest_receiver.PATH, wrong, ACK, self.key('iaia-reply'), request=raw)
        with self.assertRaises(ContractError):
            private_delivery._verify_ack(SimpleNamespace(key=self.key), private_ingest_receiver.PATH, wrongly_bound,
                                         raw, original, 'iaia-reply')

    @staticmethod
    def key(purpose):
        return lambda: private_transport.credential(Path(os.environ['PRIVATE_TRANSFER_CREDENTIAL_DIR']), purpose)

    def test_real_pdf_shared_digest_stays_private_and_download_revokes(self):
        owner_a, ana = self.account()
        owner_b, bruno = self.account()
        checksum = sha256(self.fixture).hexdigest()
        public = '/public-f4ready-proof/sha256/' + checksum
        self.assertIn(s3_request('PUT', public, self.s3_public, self.fixture)[0], (200, 201))
        id_a = self._upload(ana, self.fixture)
        id_b = self._upload(bruno, self.fixture)
        self.ready(ana, id_a)
        self.ready(bruno, id_b)
        self.assertEqual(bruno.request('GET', f'{API}/{id_a}/content')[0], 404)
        self.assertEqual(bruno.request('DELETE', f'{API}/{id_a}')[0], 404)
        self.assertEqual(ana.request('DELETE', f'{API}/{id_a}', csrf=False)[0], 401)
        status, body, headers = ana.request('GET', f'{API}/{id_a}/content')
        self.assertEqual((status, body, headers['cache-control']), (200, self.fixture, 'no-store'))
        self.assertTrue(headers['content-disposition'].startswith('attachment;'))
        key_a, digest_a, command_a = self._scope(owner_a, id_a)
        key_b, digest_b, _ = self._scope(owner_b, id_b)
        self.assertEqual((digest_a, digest_b), (checksum, checksum))
        self.assertNotEqual(key_a, key_b)
        path_a, path_b = (f'/private-uploads-proof/owners/{owner}/{key}'
                          for owner, key in ((owner_a, key_a), (owner_b, key_b)))
        self.assertEqual(s3_request('GET', path_a, self.s3_public)[0], 403)
        self.assertEqual(s3_request('GET', public, self.s3_private)[0], 403)
        with self.iaia() as connection:
            count, = connection.execute('''SELECT count(*) FROM dentro_iaia_private_document_page
                WHERE command_id=%s AND length(text_content)>0 AND length(search_document)>0''', (command_a,)).fetchone()
        self.assertGreater(count, 0)
        self._replay(command_a)
        self.assertEqual(ana.request('PUT', f'{API}/{id_a}/content', self.fixture, content_type='application/pdf')[0], 200)
        self.assertEqual(ana.request('DELETE', f'{API}/{id_a}')[0], 204)
        self.assertEqual(ana.request('GET', f'{API}/{id_a}/content')[0], 404)
        self.await_true(lambda: s3_request('GET', path_a, self.s3_private)[0] == 404, 'Purged S3 pin still exists')
        self.await_true(lambda: self._purged(command_a), 'Purge acknowledgment did not settle quota')
        self._replay(command_a)
        self.assertEqual(s3_request('GET', path_b, self.s3_private)[:2], (200, self.fixture))
        self.assertEqual(s3_request('GET', public, self.s3_public)[:2], (200, self.fixture))
        self.assertEqual(bruno.request('GET', f'{API}/{id_b}/content')[:2], (200, self.fixture))

    def _purged(self, command):
        with connect('vps') as connection:
            return connection.execute('''SELECT q.state='cancelled' AND p.purged_at IS NOT NULL
                FROM dentro_app_private_object p JOIN dentro_app_work_reservation q
                ON (p.owner_id,p.command_id)=(q.owner_id,q.dispatch_id)
                WHERE p.command_id=%s''', (command,)).fetchone()[0]

    def test_malformed_and_encrypted_pdf_do_not_charge_storage(self):
        from pypdf import PdfWriter

        owner, browser = self.account()
        encrypted = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt(secrets.token_hex(12))
        writer.write(encrypted)
        for invalid in (b'not a PDF', encrypted.getvalue()):
            with self.subTest(size=len(invalid)):
                self._upload(browser, invalid, expected='failed')
        with connect('vps') as connection:
            row = connection.execute('''SELECT count(*) FILTER (WHERE state='failed' AND settled_bytes IS NULL),
                count(*) FILTER (WHERE state='dispatched') FROM dentro_app_work_reservation WHERE owner_id=%s''',
                (owner,)).fetchone()
        self.assertEqual(row, (2, 0))
        with self.iaia() as connection:
            stages, = connection.execute('SELECT count(*) FROM dentro_iaia_upload_stage WHERE owner_id=%s',
                                         (owner,)).fetchone()
        self.assertEqual(stages, 0)

    def test_interrupted_browser_upload_reissues_the_exact_pending_file(self):
        owner, browser = self.account()
        upload_id = self.begin(browser, self.fixture)
        path = f'{API}/{upload_id}/content'
        browser.interrupt(path, self.fixture)
        with self.iaia() as connection:
            count, = connection.execute('SELECT count(*) FROM dentro_iaia_upload_stage WHERE owner_id=%s',
                                         (owner,)).fetchone()
        self.assertEqual(count, 0)
        wrong = b'!' + self.fixture[1:]
        self.assertEqual(browser.request('PUT', path, wrong, content_type='application/pdf')[0], 400)
        status, raw, _ = browser.request('PUT', path, self.fixture, content_type='application/pdf')
        self.assertEqual(status, 200, raw)
        self.ready(browser, upload_id)
        self.assertEqual(browser.request('GET', path)[:2], (200, self.fixture))

    def test_erasure_revokes_session_and_clears_private_passages(self):
        owner, browser = self.account()
        upload_id = self._upload(browser, self.fixture)
        self.ready(browser, upload_id)
        _, _, command = self._scope(owner, upload_id)
        with connect('vps') as connection:
            request_account_erasure(connection, browser.cookie.split('=', 1)[1], browser.csrf, uuid.uuid4())
        self.assertEqual(browser.request('GET', f'{API}/{upload_id}/content')[0], 401)
        self.await_true(lambda: self._purged(command), 'Erased owner upload did not reconcile')
        with self.iaia() as connection:
            count, = connection.execute('SELECT count(*) FROM dentro_iaia_private_document_page WHERE command_id=%s',
                                        (command,)).fetchone()
        self.assertEqual(count, 0)

    def test_publication_rechecks_revocation_after_waiting_for_the_event_lane(self):
        owner, browser = self.account()
        with self.iaia() as connection:
            connection.execute("""INSERT INTO dentro_iaia_transfer_lane (stream,allocated)
                VALUES ('iaia-events',0) ON CONFLICT DO NOTHING""")
        with self.iaia() as locked:
            locked.execute("SELECT allocated FROM dentro_iaia_transfer_lane WHERE stream='iaia-events' FOR UPDATE")
            upload_id = self._upload(browser, self.fixture)
            with self.iaia() as observer:
                observer.autocommit = True

                def worker_is_waiting():
                    return observer.execute('''SELECT 1 FROM pg_stat_activity WHERE pid<>pg_backend_pid()
                        AND wait_event_type='Lock' AND clock_timestamp()-query_start < interval '1 second' AND query LIKE
                        'INSERT INTO public.dentro_iaia_transfer_lane AS lane%%' LIMIT 1''').fetchone()

                self.await_true(worker_is_waiting, 'The worker did not reach the locked publication lane')
            with connect('vps') as connection:
                self.assertEqual(private_authority.revoke_authorization(connection, owner, 1), 2)
        _, _, command = self._scope(owner, upload_id)
        self.await_true(lambda: self._purged(command), 'Revoked upload was not purged')
        with self.iaia() as connection:
            count, = connection.execute('''SELECT count(*) FROM dentro_iaia_transfer_outbox
                WHERE envelope->'payload'->>'command_id'=%s''', (str(command),)).fetchone()
        self.assertEqual(count, 0)
        self.assertEqual(browser.request('GET', f'{API}/{upload_id}/content')[0], 404)


if __name__ == '__main__':
    unittest.main()
