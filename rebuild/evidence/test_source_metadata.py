"""Actual PostgreSQL authority checks that never hydrate document bytes on metadata reads."""
import copy
import os
from pathlib import Path
from uuid import uuid4
import unittest

import psycopg
from psycopg.types.json import Jsonb

from rebuild.blind.test_handoff import NOTICE, POLICY, ROOT, WINDOW, receipt
from rebuild.evidence.source import resolve_metadata, load_version, _resolve_metadata_locked, _load_locked
from rebuild.core.encoding import digest
from rebuild.listings.routes import register, recover, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.listings.store import StalePage

AUTHORITY = {'authority_url': 'https://authority.gov.br/official', 'scope': 'Metadata source fixture',
             'link_text': 'Metadata source fixture', 'effective_from': '2026-01-01',
             'effective_until': '2026-12-31', 'adapter': 'handoff-v1'}


class RecordingConnection(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        self.queries.append(str(query))
        return super().execute(query, *args, **kwargs)


class MetadataSourceTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.source, self.listing = 'metadata-source-' + uuid4().hex, 'notice'
        self.raw = b'%PDF-1.4 unique metadata fixture ' + uuid4().hex.encode()
        self.inputs = {'adapter': 'handoff-v1', 'revision': 1, 'pages': [ROOT],
                       'handoff': {'notice': copy.deepcopy(NOTICE), 'policy': copy.deepcopy(POLICY), 'window': list(WINDOW)}}
        register(self.connection, self.source, self.listing, AUTHORITY, self.inputs)
        self.acquire(self.inputs, 1)
        self.publication, self.item_digest = self.connection.execute('''SELECT native_id,item_digest
            FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s''', (self.source,)).fetchone()

    def tearDown(self):
        with self.connection.transaction():
            self.connection.execute('DELETE FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (self.source,))
            scans = [row[0] for row in self.connection.execute('''SELECT scan_id FROM public.dentro_iaia_listing_scan
                WHERE source_key=%s''', (self.source,)).fetchall()]
            for table in ('discovery_candidate', 'discovery_frontier', 'listing_item', 'listing_page', 'listing_scan'):
                self.connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE scan_id=ANY(%s)', (scans,))
            self.connection.execute('DELETE FROM public.dentro_iaia_listing_route WHERE source_key=%s', (self.source,))
        self.connection.close()

    def acquire(self, inputs, generation):
        pages = {inputs['pages'][0]: '<a href="edicao">Concurso Público 007/2026</a>',
                 ROOT + 'edicao': '<li>10/11/2026 <a href="a.pdf">A</a></li>', ROOT + 'a.pdf': self.raw}
        def fetcher(url, allowed, deadline, *, max_bytes):
            body = pages[url]
            return receipt(url, body, 'application/pdf' if isinstance(body, bytes) else 'text/html')
        return run(self.connection, self.source, self.listing, inputs, route_generation=generation, fetcher=fetcher)

    def resolve(self, connection=None):
        return resolve_metadata(self.connection if connection is None else connection, self.source, self.listing,
                                self.publication, self.item_digest)

    def test_metadata_is_immutable_consistent_and_sql_never_selects_raw_body(self):
        with RecordingConnection.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as recorded:
            recorded.queries = []
            metadata = self.resolve(recorded)
            self.assertTrue(recorded.queries)
            self.assertTrue(all('raw_body' not in query.lower() for query in recorded.queries))
            self.assertEqual(metadata, self.resolve(recorded))
            self.assertEqual(len(metadata.binding_digest), 64)
            self.assertFalse(hasattr(metadata.attachments[0], 'raw'))
            recorded.queries.clear()
            full = load_version(recorded, self.source, self.listing, self.publication, self.item_digest)
            self.assertTrue(any('select raw_body' in query.lower() for query in recorded.queries))
            self.assertEqual(full.attachments[0].raw, self.raw)
            self.assertEqual((metadata.scan_id, metadata.generation, metadata.attachments[0].content_digest),
                             (full.scan_id, full.generation, digest(self.raw)))
            with self.assertRaises(AttributeError):
                metadata.generation = 100

    def test_replacement_requires_current_reacquisition_then_revocation_fences_metadata(self):
        first = self.resolve()
        replacement = copy.deepcopy(self.inputs)
        replacement.update(revision=2, pages=[ROOT + 'moved'])
        replacement['handoff']['notice']['text'] = NOTICE['text'].replace(ROOT, ROOT + 'moved')
        authority = f'<a href="{ROOT}moved">{AUTHORITY["link_text"]}</a>'.encode()
        root = '<a href="edicao">Concurso Público 007/2026</a>'.encode()
        generation = recover(self.connection, self.source, self.listing, 1, replacement, '2026-11-17',
                             fetcher=lambda url, deadline: authority if url == AUTHORITY['authority_url'] else root)
        with self.assertRaises(StalePage):
            self.resolve()
        self.acquire(replacement, generation)
        current = self.resolve()
        self.assertEqual(current.generation, 2)
        self.assertNotEqual((current.scan_id, current.binding_digest), (first.scan_id, first.binding_digest))
        self.assertEqual(current.attachments[0].content_digest, first.attachments[0].content_digest)
        revoke(self.connection, self.source, self.listing, 2, 'Synthetic metadata revocation')
        with self.assertRaises(StalePage):
            self.resolve()

    def test_foreign_receipt_and_foreign_publication_do_not_authorize_metadata(self):
        metadata = self.resolve()
        with self.connection.transaction(force_rollback=True):
            self.connection.execute('''UPDATE public.dentro_iaia_listing_page SET discovery_evidence=
                jsonb_set(discovery_evidence,'{task,document_id}',%s) WHERE scan_id=%s AND page_number=%s''',
                (Jsonb('f' * 64), metadata.scan_id, metadata.attachments[0].receipt_page))
            with self.assertRaises(ValueError):
                _resolve_metadata_locked(self.connection, self.source, self.listing, self.publication, self.item_digest)
            with self.assertRaises(ValueError):
                _load_locked(self.connection, self.source, self.listing, self.publication, self.item_digest)
        self.assertEqual(self.resolve(), metadata)

    def test_metadata_does_not_replace_full_byte_validation(self):
        original = self.resolve()
        with self.connection.transaction(force_rollback=True):
            self.connection.execute('''UPDATE public.dentro_iaia_institution_document SET raw_body=%s
                WHERE document_digest=%s''', (b'%PDF-1.4 deliberately changed bytes', digest(self.raw)))
            current = _resolve_metadata_locked(self.connection, self.source, self.listing, self.publication, self.item_digest)
            self.assertEqual(current, original)
            with self.assertRaisesRegex(ValueError, 'bytes, receipt or acquired digest differs'):
                _load_locked(self.connection, self.source, self.listing, self.publication, self.item_digest)
        self.assertEqual(load_version(self.connection, self.source, self.listing, self.publication, self.item_digest).attachments[0].raw, self.raw)


if __name__ == '__main__':
    unittest.main()
