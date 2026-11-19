"""Exercise real PDF/HTML extraction and isolated PostgreSQL page recovery."""
from contextlib import contextmanager
from dataclasses import replace
import io
import os
from pathlib import Path
import subprocess
import time
import unittest
from uuid import uuid4

import psycopg
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rebuild.institutions.source import digest
from rebuild.listings import dossier_extraction_store as store
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.dossier_extraction_page import Evidence, extract_html, extract_pdf_page, image_inventory
from rebuild.native.adapter import NativeExtractionError, open_document
from rebuild.native.pixel_vision import PixelVisionProvider
from rebuild.native.test_pixel_vision import PINS, endpoint

_FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


def _pdf(*operations):
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'),
    }))
    for commands in operations:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(commands)
        page[NameObject('/Contents')] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@contextmanager
def _open(raw):
    with open_document(raw, deadline=time.monotonic() + 10) as document:
        yield document, image_inventory(document)


class DossierExtractionTests(unittest.TestCase):
    def test_two_columns_and_true_blank(self):
        raw = _pdf(b'BT /F1 15 Tf 40 700 Td (Left column 123) Tj 0 -20 Td (Left line two) Tj ET '
                   b'BT /F1 15 Tf 340 700 Td (Right column 456) Tj 0 -20 Td (Right line two) Tj ET', b'')
        with _open(raw) as (document, images):
            two_columns = extract_pdf_page(document, 1, images.get(1, ()))
            self.assertEqual((two_columns.state, two_columns.method), ('indexed', 'poppler-layout'))
            self.assertRegex(two_columns.text, r'Left column 123\s{3,}Right column 456')
            self.assertRegex(two_columns.text, r'Left line two\s{3,}Right line two')
            blank = extract_pdf_page(document, 2, images.get(2, ()))
            self.assertEqual((blank.state, blank.text), ('blank', None))
            self.assertTrue(blank.decision['all_pixels_white'])

    def test_image_only_scan_uses_real_ocr_and_retains_validation_qualification(self):
        raw = (_FIXTURES / 'scanned_official_act.pdf').read_bytes()
        with _open(raw) as (document, images):
            scanned = extract_pdf_page(document, 1, images[1])
        self.assertEqual(scanned.method, 'tesseract-tsv')
        self.assertGreater(scanned.decision['ocr_words'], 0)
        self.assertFalse(scanned.decision['literal_verified'])
        self.assertIn(scanned.state, ('indexed', 'vision_pending'))
        if scanned.state == 'indexed':
            self.assertIn('CONCURSO', scanned.text)

    def test_native_tool_failure_still_reaches_actual_ocr(self):
        raw = (_FIXTURES / 'scanned_official_act.pdf').read_bytes()
        with _open(raw) as (document, images):
            output = extract_pdf_page(replace(document, text_tool='/bin/false'), 1, images[1])
        self.assertEqual(output.method, 'tesseract-tsv')
        self.assertIn('Native tool rejected the source', output.decision['native_or_blank_issues'])
        self.assertGreater(output.decision['ocr_words'], 0)

    def test_native_and_raster_content_are_distinguished(self):
        render = subprocess.run(['pdftoppm', '-f', '1', '-l', '1', '-r', '150', '-png', '-singlefile',
                                 str(_FIXTURES / 'scanned_official_act.pdf')], check=True,
                                capture_output=True, timeout=10)
        raster = io.BytesIO()
        with Image.open(io.BytesIO(render.stdout)) as image:
            image.convert('RGB').save(raster, format='PDF', resolution=150)
        raster.seek(0)
        writer, out = PdfWriter(clone_from=raster), io.BytesIO()
        native = PdfReader(io.BytesIO(_pdf(b'BT /F1 18 Tf 60 770 Td (NATIVE LAYER 345) Tj ET'))).pages[0]
        writer.pages[0].merge_page(native)
        writer.write(out)
        with _open(out.getvalue()) as (document, images):
            mixed = extract_pdf_page(document, 1, images[1])
        self.assertIn(mixed.method, ('tesseract-tsv', 'layout+tesseract-tsv'))
        self.assertIn('NATIVE LAYER 345', mixed.text)
        self.assertGreater(mixed.decision['ocr_words'], mixed.decision['native_words'])
        self.assertFalse(mixed.decision['literal_verified'])

    def test_corrupt_source_and_inert_html(self):
        raw = b'%PDF-1.4\nmissing_xref\n%%EOF'
        with self.assertRaises(NativeExtractionError), _open(raw):
            pass
        html = extract_html(b'<head><title>Invisible</title></head><body><script>secret()</script>'
                            b'<p>Edital 123 &amp; anexo</p><style>.test{}</style></body>')
        self.assertEqual((html.state, html.text), ('indexed', 'Edital 123 & anexo'))
        self.assertEqual(extract_html(b'<script>dynamicOnly()</script>').state, 'unsupported')


class _Storage:
    def __init__(self, raw):
        self.raw = raw
        self.calls = 0

    def read(self, checksum):
        self.calls += 1
        return self.raw


class DossierQueueTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if dsn is None:
            self.skipTest('isolated PostgreSQL test DSN is required')
        self.connection = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(self.connection.close)
        transaction = self.connection.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(transaction.__exit__, None, None, None)

    def _worker(self, *operations):
        # A unique PDF comment keeps parallel test runs from sharing cached evidence.
        raw = _pdf(*operations) + b'\n%' + uuid4().hex.encode() + b'\n'
        checksum = digest(raw)
        self.connection.execute(f'INSERT INTO {store._BODY} VALUES (%s,%s)', (checksum,len(raw)))
        self.connection.execute(f'INSERT INTO {store._DOCUMENT} (content_digest,format) VALUES (%s,\'pdf\')',
                                (checksum,))
        storage = _Storage(raw)
        worker = Worker(storage)
        self.addCleanup(worker.close)
        return worker, checksum

    def test_one_failed_page_can_recover_without_repeating_committed_page(self):
        line = b'BT /F1 14 Tf 50 700 Td (Pagamento 12345) Tj ET'
        worker, checksum = self._worker(line, line)
        self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'indexed': 1})
        # Simulate an interrupted storage fetch for the second page on a new worker.
        worker.close()
        raw = worker.storage.raw
        worker.storage.raw = raw[:-1]
        self.assertEqual(worker.run(self.connection, limit=1), {'cpu_failed': 1})
        worker.storage.raw = raw
        self.assertEqual(worker.run(self.connection, limit=1), {'indexed': 1})
        rows = self.connection.execute(f'''SELECT unit,state,cpu_attempts FROM {store._UNIT}
            WHERE content_digest=%s ORDER BY unit''', (checksum,)).fetchall()
        self.assertEqual(rows, [(1,'indexed',1),(2,'indexed',2)])
        self.assertEqual(worker.run(self.connection, limit=1), {})
        count = self.connection.execute(f'''SELECT count(*) FROM {store._UNIT} WHERE content_digest=%s
            AND state='indexed' AND to_tsvector('portuguese',text_content) @@ plainto_tsquery('portuguese','pagamento')''',
            (checksum,)).fetchone()[0]
        self.assertEqual(count, 2)

    def test_last_expired_lease_cannot_commit_or_repeat(self):
        worker, checksum = self._worker(b'')
        self.assertEqual(worker.run(self.connection, limit=1), {'ready': 1})
        for _ in range(3):
            task = store.claim_unit(self.connection, vision=False)
            self.connection.execute(f'''UPDATE {store._UNIT} SET leased_until=clock_timestamp()-interval '1 second'
                WHERE content_digest=%s''', (checksum,))
        self.assertEqual(store.save_cpu(self.connection, task, Evidence('blank', 'fixture', '1')), 'held')
        self.assertEqual(worker.run(self.connection, limit=1), {})
        row = self.connection.execute(f'SELECT state,issue,cpu_attempts FROM {store._UNIT} WHERE content_digest=%s',
                                      (checksum,)).fetchone()
        self.assertEqual(row, ('unresolved','cpu_lease_exhausted',3))
        self.assertIsNone(store.claim_unit(self.connection, vision=False))

    def test_qwen_http_fixture_only_receives_unresolved_page(self):
        native = b'BT /F1 14 Tf 50 700 Td (Native accepted) Tj ET'
        graphic = b'0 0 0 rg 100 100 400 400 re f'
        worker, checksum = self._worker(native, graphic)
        self.assertEqual(worker.run(self.connection, limit=3), {'ready': 1, 'indexed': 1, 'vision_pending': 1})
        with endpoint() as (url, server):
            provider = PixelVisionProvider(url, PINS, admitted=True, deadline_seconds=20)
            self.assertEqual(worker.run(self.connection, limit=2, provider=provider), {'unresolved': 1})
            self.assertEqual(server.calls.count('/api/chat'), 2)
        rows = self.connection.execute(f'''SELECT unit,state,cpu_attempts,vision_attempts,vision_candidate
            FROM {store._UNIT} WHERE content_digest=%s ORDER BY unit''', (checksum,)).fetchall()
        self.assertEqual(rows[0], (1,'indexed',1,0,None))
        self.assertEqual(rows[1][:4], (2,'unresolved',1,1))
        self.assertEqual([strip['transcript'] for strip in rows[1][4]['strips']], ['18ª Turma'] * 2)
        self.assertFalse(rows[1][4]['literal_verified'])
