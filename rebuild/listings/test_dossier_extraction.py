"""Exercise real PDF/HTML extraction and isolated PostgreSQL page recovery."""
from contextlib import contextmanager, nullcontext
from dataclasses import replace
import io
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from backend.runtime.gpu_lock import GPUBusy, gpu_lease
from rebuild.institutions.source import digest
from rebuild.listings import dossier_extraction_store as store
from rebuild.listings.dossier_counterparts import PageSpan, audit_counterpart
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.dossier_extraction_page import Evidence, extract_html, extract_pdf_page, image_inventory
from rebuild.listings.dossier_extraction_regions import _same_word_area, inspect_region, page_regions
from rebuild.listings.dossier_table_cells import _horizontal_crosses_rule, _line_raster, _order_evidence, _ruled_cell
from rebuild.native.adapter import NativeExtractionError, _run, open_document
from rebuild.native.ocr import FIELDS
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


_TABLE = (b'BT /F1 14 Tf 42 707 Td (CONCURSO) Tj 0 -18 Td (EDITAL) Tj ET '
          b'0.75 w 32 704 m 140 704 l S')
_CELL = (b'BT /F1 14 Tf 42 707 Td (CONCURSO) Tj 0 -18 Td (EDITAL) Tj ET '
         b'0.75 w 32 679 108 44 re S')
_CELL_TSV = '\t'.join(FIELDS).encode() + (
    b'\n5\t1\t1\t1\t1\t1\t153\t206\t83\t83\t25\tuncertain'
    b'\n5\t1\t1\t1\t1\t2\t219\t210\t30\t27\t96\tprevious\n')
_MERGED = {'order': 0, 'bbox': [42, 74, 125, 104], 'text': 'uncertain', 'confidence': 25}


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

    def test_focused_geometry_rejects_a_single_line_within_a_merged_box(self):
        self.assertTrue(_same_word_area((0, 0, 48, 12), (1, 1, 49, 12)))
        self.assertFalse(_same_word_area((0, 0, 48, 24), (0, 0, 48, 12)))
        self.assertFalse(_same_word_area((0, 0, 48, 12), (0, 0, 72, 12)))

    def test_ruled_rows_require_both_lines_and_cannot_interleave_existing_words(self):
        regions = {'dimensions': (612, 792), 'words': [_MERGED], 'native': []}
        with _open(_pdf(_TABLE)) as (document, _):
            receipt = inspect_region(document, 1, regions, _MERGED)
            self.assertEqual(receipt['validation'], {'state': 'validated', 'method': 'bounded-table-rows',
                                                     'literal': 'CONCURSO\nEDITAL'}, receipt)
            self.assertEqual(receipt['table_rows']['separators'][0][-1], 'ruling')
            sibling = {'order': 1, 'bbox': [140, 75, 170, 85], 'text': 'OUTRO', 'confidence': 90}
            receipt = inspect_region(document, 1, regions | {'words': [_MERGED, sibling]}, _MERGED)
        self.assertEqual(receipt['validation'], {'state': 'unresolved',
                                                 'issue': 'row_replacement_would_interleave_existing_words'})

    def test_ruled_rows_reject_overlapping_native_words(self):
        native = {'bbox': [42, 90, 91, 103]}
        regions = {'dimensions': (612, 792), 'words': [_MERGED], 'native': [native]}
        with _open(_pdf(_TABLE)) as (document, _):
            receipt = inspect_region(document, 1, regions, _MERGED)
        self.assertEqual(receipt['validation']['state'], 'unresolved')
        self.assertEqual(receipt['table_rows']['lines'][1]['issue'], 'row_word_geometry_differs')

    def test_closed_cell_rejects_ink_crossing_a_proven_rule(self):
        image = Image.new('RGB', (150, 150), 'white')
        ink = ImageDraw.Draw(image)
        ink.rectangle((10, 10, 100, 100), outline='black', width=2)
        ink.rectangle((30, 20, 50, 40), fill='black')
        ink.rectangle((70, 90, 78, 105), fill='black')
        frame = _ruled_cell(image.convert('L'), (9, 9, 19.8, 32.4))
        self.assertEqual(frame, ((10, 12), (10, 12), (99, 101), (99, 101)))
        _, (rows, _, _) = _line_raster(image, frame)
        self.assertTrue(_horizontal_crosses_rule(image, frame, rows))

    def test_closed_cell_rejects_same_column_neighbor_in_reverse_order(self):
        frame = ((10, 12), (10, 12), (99, 101), (99, 101))
        previous = {'order': 1, 'bbox': [12, 39, 18, 43], 'text': 'PREVIOUS'}
        target = {'order': 2, 'bbox': [12, 15, 18, 19], 'text': 'TARGET'}
        self.assertEqual(_order_evidence([previous, target], [target], frame)['conflicts'], [previous])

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


class _DossierDatabase(unittest.TestCase):
    def setUp(self):
        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if dsn is None:
            self.skipTest('isolated PostgreSQL test DSN is required')
        self.connection = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(self.connection.close)

    def _worker(self, *operations, raw=None):
        # A unique PDF comment keeps parallel test runs from sharing cached evidence.
        if raw is None:
            raw = _pdf(*operations)
        raw += b'\n%' + uuid4().hex.encode() + b'\n'
        checksum = digest(raw)
        self.connection.execute(f'INSERT INTO {store._BODY} VALUES (%s,%s)', (checksum,len(raw)))
        self.connection.execute(f'INSERT INTO {store._DOCUMENT} (content_digest,format) VALUES (%s,\'pdf\')',
                                (checksum,))
        storage = _Storage(raw)
        worker = Worker(storage)
        self.addCleanup(worker.close)
        return worker, checksum


class DossierQueueTests(_DossierDatabase):
    def setUp(self):
        super().setUp()
        transaction = self.connection.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(transaction.__exit__, None, None, None)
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

class DossierVisionTests(_DossierDatabase):
    def _table_worker(self, contents=_TABLE):
        with _open(_pdf(contents)) as (document, _):
            raster = subprocess.run(['pdftoppm', '-r', '200', '-png', '-singlefile', str(document.path)],
                                    check=True, capture_output=True, timeout=10).stdout
        writer = PdfWriter(clone_from=io.BytesIO(_pdf(b'q 612 0 0 792 0 0 cm /Table Do Q')))
        image_stream = DecodedStreamObject()
        with Image.open(io.BytesIO(raster)) as image:
            image_stream.set_data(image.convert('L').point(lambda value: 0 if value < 128 else 255).tobytes())
            image_stream.update({NameObject('/Width'): NumberObject(image.width),
                                 NameObject('/Height'): NumberObject(image.height)})
        image_stream.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                             NameObject('/ColorSpace'): NameObject('/DeviceGray'),
                             NameObject('/BitsPerComponent'): NumberObject(8)})
        writer.pages[0]['/Resources'][NameObject('/XObject')] = DictionaryObject(
            {NameObject('/Table'): writer._add_object(image_stream.flate_encode())})
        output = io.BytesIO()
        writer.write(output)
        worker, checksum = self._worker(raw=output.getvalue())
        for relation in (store._BODY, store._DOCUMENT, store._UNIT):
            self.addCleanup(self.connection.execute, f'DELETE FROM {relation} WHERE content_digest=%s', (checksum,))
        return worker, checksum

    def test_bounded_table_rows_publish_without_model_dispatch(self):
        worker, checksum = self._table_worker()
        scope = [(checksum, 1)]
        tsv = '\t'.join(FIELDS).encode() + b'\n5\t1\t1\t1\t1\t1\t116\t206\t231\t83\t25\tuncertain\n'
        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=tsv):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(self._search(checksum, 'concurso'), [])
            task = store.claim_unit(self.connection, vision=True, scope=scope)
            evidence = store.vision_cpu_evidence(self.connection, task)
            previous = {'policy_revision': 2, 'method': 'qwen-pixel', 'state': 'unresolved',
                        'all_unread_regions_validated': False, 'region_count': 1,
                        'source_ocr_sha256': evidence[0]['ocr_candidate_sha256'],
                        'regions': [{'order': 0, 'validation': {'state': 'unresolved', 'issue': 'attempt_unknown'}}]}
            self.assertEqual(store.save_vision(self.connection, task, previous, attempted=False,
                                               evidence=evidence), 'unresolved')
            self.assertEqual(store.resume_table_rows(self.connection, scope), 1)
            self.assertEqual(store.resume_table_rows(self.connection, scope), 0)
            result = worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope)
        row = self.connection.execute(f"""SELECT text_content,vision_candidate FROM {store._UNIT}
            WHERE content_digest=%s AND unit=1""", (checksum,)).fetchone()
        self.assertEqual(result, {'indexed': 1}, row[1])
        self.assertEqual(self._search(checksum, 'concurso & edital'), [(1,)])
        self.assertEqual(row[0], 'CONCURSO\nEDITAL')
        self.assertEqual(row[1]['regions'][0]['validation']['method'], 'bounded-table-rows')
        self.assertEqual(row[1]['prior_region_run'], previous)

    def test_bounded_table_rows_with_interleaving_neighbor_stay_unresolved(self):
        worker, checksum = self._table_worker()
        tsv = '\t'.join(FIELDS).encode() + (
            b'\n5\t1\t1\t1\t1\t1\t116\t206\t231\t83\t25\tuncertain'
            b'\n5\t1\t1\t1\t1\t2\t389\t208\t80\t27\t95\tOUTRO\n')
        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=tsv):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory,
                                               scope=[(checksum, 1)]), {'unresolved': 1})
        row = self.connection.execute(f"""SELECT text_content,vision_candidate FROM {store._UNIT}
            WHERE content_digest=%s AND unit=1""", (checksum,)).fetchone()
        self.assertIsNone(row[0])
        self.assertEqual(row[1]['regions'][0]['validation']['issue'], 'row_replacement_would_interleave_existing_words')
        self.assertEqual(self._search(checksum, 'concurso'), [])

    def test_clipped_rows_automatically_rebuild_entire_cell_and_replace_known_neighbors(self):
        worker, checksum = self._table_worker(_CELL)
        scope = [(checksum, 1)]
        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=_CELL_TSV):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(self._search(checksum, 'concurso'), [])
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope, limit=1),
                             {'vision_pending': 1})
            pending = self.connection.execute(f"""SELECT vision_attempts,vision_candidate FROM {store._UNIT}
                WHERE content_digest=%s AND unit=1""", (checksum,)).fetchone()
            self.assertEqual(pending[0], 0)
            prior = pending[1]['prior_region_run']
            self.assertEqual(prior['policy_revision'], 3)
            self.assertEqual(prior['regions'][0]['table_rows']['issue'], 'row_ink_reaches_left_or_right')
            self.assertEqual(self._search(checksum, 'concurso'), [])
            outcome = worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope)
        text, version, attempts, candidate = self.connection.execute(f"""SELECT text_content,method_version,
            vision_attempts,vision_candidate FROM {store._UNIT} WHERE content_digest=%s AND unit=1""",
            (checksum,)).fetchone()
        self.assertEqual(outcome, {'indexed': 1}, candidate['table_cells'])
        self.assertEqual((text, version, attempts), ('CONCURSO\nEDITAL', '4', 0))
        self.assertEqual(candidate['prior_region_run'], prior)
        self.assertEqual(candidate['regions'][0]['validation']['method'], 'bounded-table-cell')
        cell = candidate['table_cells'][0]['evidence']
        self.assertEqual([word['order'] for word in cell['source_words']], [0, 1])
        self.assertEqual([line['literal'] for line in cell['lines']], ['CONCURSO', 'EDITAL'])
        self.assertEqual(self._search(checksum, 'concurso & edital'), [(1,)])
        self.assertEqual(self._search(checksum, 'previous'), [])

    def test_v4_cannot_publish_after_its_saved_candidate_changes(self):
        worker, checksum = self._table_worker(_CELL)
        scope = [(checksum, 1)]
        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=_CELL_TSV):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope, limit=1),
                             {'vision_pending': 1})
            task = store.claim_unit(self.connection, vision=True, scope=scope)
            evidence = store.vision_cpu_evidence(self.connection, task)
            previous = store.vision_progress(self.connection, task)
            self.connection.execute(f"""UPDATE {store._UNIT} SET vision_candidate=vision_candidate || '{{"new":true}}'
                WHERE content_digest=%s AND unit=1""", (checksum,))
            self.assertEqual(store.save_vision(self.connection, task, previous, attempted=False, evidence=evidence,
                                               text='unexpected', previous=previous), 'held')
        self.assertEqual(self._search(checksum, 'unexpected'), [])

    def _hold_for_layout_review(self, worker, checksum, through=6):
        self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
        task = store.claim_unit(self.connection, vision=True, scope=[(checksum, 1)])
        evidence = store.vision_cpu_evidence(self.connection, task)
        source = page_regions(worker, task, evidence)
        regions = [{'order': word['order'], 'bbox': word['bbox'], 'validation': {'state': 'unresolved'}}
                   for word in source['unread']]
        receipt = {'policy_revision': 3, 'method': 'qwen-pixel', 'regions': regions,
                   'region_count': len(regions), 'state': 'unresolved', 'all_unread_regions_validated': False,
                   'source_ocr_sha256': evidence[0]['ocr_candidate_sha256']}
        for revision in range(4, through + 1):
            receipt = receipt | {'policy_revision': revision, 'method': 'table-cell-replay',
                                 'prior_region_run': receipt, 'table_cells': []}
        self.assertEqual(store.save_vision(self.connection, task, receipt, attempted=False, evidence=evidence),
                         'unresolved')
        return receipt

    def test_remaining_replay_indexes_only_complete_source_replacement(self):
        lines = b'0.36 w 90 648 m 104.4 648 l 90 630 m 104.4 630 l 90 612 m 104.4 612 l S'
        pdf = b'BT /F1 14 Tf 40 710 Td (CONCURSO) Tj ET ' + lines
        complete = '\t'.join(FIELDS).encode() + (
            b'\n5\t1\t1\t1\t1\t1\t110\t195\t200\t40\t95\tCONCURSO'
            b'\n5\t1\t1\t1\t1\t2\t264\t398\t9\t4\t25\t_'
            b'\n5\t1\t1\t1\t1\t3\t264\t448\t9\t4\t25\t_'
            b'\n5\t1\t1\t1\t1\t4\t264\t498\t9\t4\t25\t_\n')
        incomplete = complete + b'5\t1\t1\t1\t1\t5\t420\t650\t60\t20\t25\tuncertain\n'
        for tsv, expected in ((complete, 'indexed'), (incomplete, 'unresolved')):
            with self.subTest(expected=expected):
                worker, checksum = self._table_worker(pdf)
                scope = [(checksum, 1)]
                with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=tsv):
                    prior = self._hold_for_layout_review(worker, checksum, through=7)
                    self.assertEqual(store.resume_table_cells(self.connection, scope, remaining=True), 1)
                    self.assertEqual(store.resume_table_cells(self.connection, scope, remaining=True), 0)
                    self.assertEqual(self._search(checksum, 'concurso'), [])
                    outcome = worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope)
                candidate = self.connection.execute(f'SELECT vision_candidate FROM {store._UNIT} WHERE content_digest=%s',
                                                    (checksum,)).fetchone()[0]
                self.assertEqual(outcome, {expected: 1}, candidate)
                self.assertEqual(candidate['prior_region_run'], prior)
                self.assertEqual(candidate['policy_revision'], 8)
                self.assertEqual(candidate['all_unread_regions_validated'], expected == 'indexed')
                self.assertEqual(self._search(checksum, 'concurso'), [(1,)] if expected == 'indexed' else [])

    def test_v4_preserves_numeric_ocr_disagreement_as_unresolved(self):
        worker, checksum = self._table_worker(_CELL)
        scope = [(checksum, 1)]
        tsv = _CELL_TSV.replace(b'previous', b'20')
        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=tsv):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope),
                             {'vision_pending': 1, 'unresolved': 1})
        candidate = self.connection.execute(f"""SELECT vision_candidate FROM {store._UNIT}
            WHERE content_digest=%s AND unit=1""", (checksum,)).fetchone()[0]
        cell = candidate['table_cells'][0]['evidence']
        self.assertEqual(cell['issue'], 'cell_numeric_tokens_changed')
        self.assertEqual(cell['proposed_literal'], 'CONCURSO\nEDITAL')
        self.assertEqual(self._search(checksum, 'concurso'), [])

    def test_counterpart_preserves_version_conflict_and_does_not_admit_page(self):
        worker, checksum = self._table_worker(_CELL)
        scope = [(checksum, 1)]
        tsv = _CELL_TSV.replace(b'previous', b'20')
        revised = _pdf(_CELL.replace(b'CONCURSO', b'CONCURSO 21'))
        original = _pdf(_CELL.replace(b'CONCURSO', b'CONCURSO 20'))
        box = (30, 70, 145, 116)
        target = PageSpan(checksum, 1, box)
        source = PageSpan(digest(revised), 1, box)
        options = {'source_url': 'https://example.org/annex.pdf', 'deadline': time.monotonic() + 45}
        with patch('rebuild.native.ocr._recognize', return_value=tsv):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            task = store.claim_unit(self.connection, vision=True, scope=scope)
            evidence = store.vision_cpu_evidence(self.connection, task)
            regions = page_regions(worker, task, evidence)
            receipts = [{'order': word['order'], 'bbox': word['bbox'], 'validation': {'state': 'unresolved'}}
                        for word in regions['unread']]
            previous = {'policy_revision': 6, 'method': 'table-cell-replay', 'state': 'unresolved',
                        'all_unread_regions_validated': False, 'region_count': len(receipts), 'regions': receipts,
                        'source_ocr_sha256': evidence[0]['ocr_candidate_sha256']}
            self.assertEqual(store.save_vision(self.connection, task, previous, attempted=False,
                                               evidence=evidence), 'unresolved')
            with self.assertRaisesRegex(NativeExtractionError, 'recorded PDF digest'):
                audit_counterpart(worker, task, evidence, previous, target, source, original, **options)
            partial = PageSpan(source.sha256, 1, (30, 70, 90, 116))
            with self.assertRaisesRegex(NativeExtractionError, 'partial, missing or excessive words'):
                audit_counterpart(worker, task, evidence, previous, target, partial, revised, **options)
            stale = previous | {'regions': [receipts[0] | {'bbox': [1, 1, 2, 2]}]}
            with self.assertRaisesRegex(NativeExtractionError, 'exact unread region plan'):
                audit_counterpart(worker, task, evidence, stale, target, source, revised, **options)
            conflict = audit_counterpart(worker, task, evidence, previous, target, source, revised, **options)
            original_source = PageSpan(digest(original), 1, box)
            support = audit_counterpart(worker, task, evidence, previous, target, original_source, original, **options)
        self.assertEqual(conflict['state'], 'supporting_evidence')
        self.assertFalse(conflict['authority_verified'])
        self.assertFalse(conflict['page_approval'])
        self.assertEqual(conflict['counterpart']['literal'], 'CONCURSO 21 EDITAL')
        self.assertEqual(conflict['held_orders_in_span'], [0])
        self.assertFalse(conflict['numeric_tokens_match'])
        self.assertFalse(support['literal_matches'])
        self.assertTrue(support['numeric_tokens_match'])
        row = self.connection.execute(f'SELECT state,vision_candidate FROM {store._UNIT} WHERE content_digest=%s',
                                      (checksum,)).fetchone()
        self.assertEqual(row, ('unresolved', previous))
        self.assertEqual(self._search(checksum, 'concurso'), [])

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_PACKAGED_RAPIDOCR') == '1', 'pinned document image required')
    def test_v5_replays_both_cells_and_preserves_partially_validated_v4(self):
        second = _CELL.replace(b'CONCURSO', b'RESULTADO').replace(b'EDITAL', b'PORTARIA')
        worker, checksum = self._table_worker(_CELL + b' q 1 0 0 1 0 -60 cm ' + second + b' Q')
        scope = [(checksum, 1)]
        tsv = _CELL_TSV + (b'5\t1\t1\t1\t1\t3\t153\t372\t83\t83\t25\tuncertain\n'
                           b'5\t1\t1\t1\t1\t4\t219\t375\t30\t27\t96\tprevious\n')

        def competing_profile(args, *rest, **kwargs):
            raw, errors = _run(args, *rest, **kwargs)
            if args[args.index('--dpi') + 1] == '800':
                raw = raw.replace(b'\tPORTARIA\n', b'\tPORTARLA\n')
            return raw, errors

        with TemporaryDirectory() as directory, patch('rebuild.native.ocr._recognize', return_value=tsv), patch(
                'rebuild.listings.dossier_cell_line_ocr._run', side_effect=competing_profile):
            self.assertEqual(worker.run(self.connection, limit=2), {'ready': 1, 'vision_pending': 1})
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope),
                             {'vision_pending': 2, 'unresolved': 1})
            prior = self.connection.execute(f'SELECT vision_candidate FROM {store._UNIT} WHERE content_digest=%s',
                                            (checksum,)).fetchone()[0]
            self.assertEqual(prior['policy_revision'], 4)
            self.assertEqual([item['validation']['state'] for item in prior['regions']], ['validated', 'unresolved'])
            self.assertEqual(store.resume_table_cells(self.connection, scope, independent=True), 1)
            self.assertEqual(store.resume_table_cells(self.connection, scope, independent=True), 0)
            self.assertEqual(self._search(checksum, 'concurso'), [])
            outcome = worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope)
        text, version, attempts, candidate = self.connection.execute(f"""SELECT text_content,method_version,
            vision_attempts,vision_candidate FROM {store._UNIT} WHERE content_digest=%s AND unit=1""",
            (checksum,)).fetchone()
        self.assertEqual(outcome, {'indexed': 1}, candidate['table_cells'])
        self.assertEqual((text, version, attempts), ('CONCURSO\nEDITAL RESULTADO\nPORTARIA', '5', 0))
        self.assertEqual(candidate['prior_region_run'], prior)
        line = candidate['table_cells'][1]['evidence']['lines'][1]
        self.assertEqual(line['independent']['qualification']['literal'], 'PORTARIA')
        self.assertEqual(self._search(checksum, 'concurso portaria'), [(1,)])

    def _vision_fixture(self, *, second_word=False):
        native = b'BT /F1 14 Tf 50 700 Td (Native accepted) Tj ET'
        graphic = b'0 0 0 rg 100 100 400 400 re f'
        worker, checksum = self._worker(native, graphic, graphic)
        for relation in (store._BODY, store._DOCUMENT, store._UNIT):
            self.addCleanup(self.connection.execute, f'DELETE FROM {relation} WHERE content_digest=%s', (checksum,))
        tsv = '\t'.join(FIELDS).encode() + b'\n5\t1\t1\t1\t1\t1\t300\t800\t40\t25\t25\tuncertain\n'
        if second_word:
            tsv += b'5\t1\t1\t1\t1\t2\t500\t800\t40\t25\t20\tmisread\n'
        ocr = patch('rebuild.native.ocr._recognize', return_value=tsv)
        ocr.start()
        self.addCleanup(ocr.stop)
        self.assertEqual(worker.run(self.connection, limit=4), {'ready': 1, 'indexed': 1, 'vision_pending': 2})
        return worker, checksum

    def test_qwen_only_receives_scoped_unresolved_page_under_shared_reservation(self):
        worker, checksum = self._vision_fixture()

        @contextmanager
        def upstream(url, directory):
            with self.assertRaises(GPUBusy), gpu_lease(directory, timeout=.01, device=0):
                pass
            try:
                yield url
            finally:
                with self.assertRaises(GPUBusy), gpu_lease(directory, timeout=.01, device=1):
                    pass

        with endpoint() as (url, server), TemporaryDirectory() as directory:
            options = {'lock_root': directory, 'scope': [(checksum, 1), (checksum, 2)], 'seconds': 25}
            with gpu_lease(directory, device=0):
                context = upstream(url, directory)
                self.assertEqual(worker.run_vision(self.connection, context, PINS, **options), {'waiting': 1})
                self.assertEqual(worker.run_vision(self.connection, context, PINS, **options), {})
            before = self.connection.execute(f'SELECT vision_attempts,vision_candidate FROM {store._UNIT} '
                'WHERE content_digest=%s AND unit=2', (checksum,)).fetchone()
            self.assertEqual(before[0], 0)
            self.assertEqual(before[1]['issue'], 'shared_gpu_busy')
            self.assertEqual(server.calls.count('/api/chat'), 0)
            self.connection.execute(f'UPDATE {store._UNIT} SET leased_until=clock_timestamp() '
                                    'WHERE content_digest=%s AND unit=2', (checksum,))
            self.assertEqual(worker.run_vision(self.connection, context, PINS, **options), {'unresolved': 1})
            self.assertEqual(worker.run_vision(self.connection, upstream(url, directory), PINS, **options), {})
            self.assertEqual(server.calls.count('/api/chat'), 1)
        rows = self.connection.execute(f'''SELECT unit,state,cpu_attempts,vision_attempts,vision_candidate
            FROM {store._UNIT} WHERE content_digest=%s ORDER BY unit''', (checksum,)).fetchall()
        self.assertEqual(rows[0], (1,'indexed',1,0,None))
        self.assertEqual(rows[2], (3,'vision_pending',1,0,None))
        self.assertEqual(rows[1][:4], (2,'unresolved',1,1))
        result = rows[1][4]
        observation = result['regions'][0]['observation']
        self.assertEqual(observation['transcript'], '18ª Turma')
        self.assertEqual(observation['page'], 2)
        self.assertEqual(observation['document_sha256'], checksum)
        self.assertEqual(result['region_count'], 1)
        self.assertFalse(result['all_unread_regions_validated'])
        self.assertFalse(result['literal_verified'])

    def test_stale_cpu_evidence_cannot_dispatch(self):
        worker, checksum = self._vision_fixture()
        self.connection.execute(f'UPDATE {store._UNIT} SET issue=%s WHERE content_digest=%s AND unit=2',
                                ('stale',checksum))
        with endpoint() as (_, server), TemporaryDirectory() as directory:
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory,
                                               scope=[(checksum, 2)]), {'unresolved': 1})
            self.assertEqual(server.calls, [])
        self.assertEqual(self.connection.execute(f'SELECT vision_attempts FROM {store._UNIT} '
            'WHERE content_digest=%s AND unit=2', (checksum,)).fetchone(), (0,))

    def test_ambiguous_response_keeps_charge_and_fences_remaining_page(self):
        worker, checksum = self._vision_fixture()
        with endpoint(mode='busy') as (url, server), TemporaryDirectory() as directory:
            options = {'lock_root': directory, 'scope': [(checksum, 2), (checksum, 3)]}
            self.assertEqual(worker.run_vision(self.connection, nullcontext(url), PINS, **options), {'unresolved': 1})
            self.assertEqual(server.calls.count('/api/chat'), 1)
        attempted, waiting = self.connection.execute(f'''SELECT state,vision_attempts,vision_candidate
            FROM {store._UNIT} WHERE content_digest=%s AND unit IN (2,3) ORDER BY unit''', (checksum,)).fetchall()
        self.assertEqual(attempted[:2], ('unresolved', 1))
        self.assertTrue(attempted[2]['regions'][0]['gateway']['unknown'])
        self.assertFalse(attempted[2]['literal_verified'])
        self.assertEqual(waiting, ('vision_pending', 0, None))

    def _search(self, checksum, query):
        return self.connection.execute(f"""SELECT unit FROM {store._UNIT} WHERE content_digest=%s
            AND state='indexed' AND to_tsvector('portuguese',text_content) @@ plainto_tsquery('portuguese',%s)
            ORDER BY unit""", (checksum, query)).fetchall()

    def test_cpu_then_qwen_checkpoint_all_regions_before_indexing(self):
        worker, checksum = self._vision_fixture(second_word=True)
        scope = [(checksum, 2)]
        self.connection.execute(f"""UPDATE {store._UNIT} SET state='unresolved',vision_attempts=1,
            vision_candidate='{{"method":"qwen-pixel","state":"transcribed"}}'::jsonb
            WHERE content_digest=%s AND unit=2""", (checksum,))
        self.assertEqual(store.resume_legacy_vision(self.connection, scope), 1)
        self.assertEqual(store.resume_legacy_vision(self.connection, scope), 0)
        focus = [
            {'literal': 'uncertain', 'engine_confidence': 90},
            {'literal': 'consulta', 'engine_confidence': 90},
        ]
        with endpoint(transcript='consulta') as (url, server), TemporaryDirectory() as directory, patch(
                'rebuild.listings.dossier_extraction_vision.focused_literal', side_effect=focus):
            options = {'lock_root': directory, 'scope': scope, 'limit': 1}
            self.assertEqual(worker.run_vision(self.connection, None, PINS, **options), {'vision_pending': 1})
            self.assertEqual(server.calls, [])
            self.assertEqual(self._search(checksum, 'uncertain'), [])
            self.assertEqual(worker.run_vision(self.connection, nullcontext(url), PINS, **options), {'indexed': 1})
            self.assertEqual(server.calls.count('/api/chat'), 1)
            self.assertEqual(self._search(checksum, 'consulta'), [(2,)])
            self.assertEqual(worker.run_vision(self.connection, None, PINS, **options), {})
        row = self.connection.execute(f"""SELECT state,method,text_content,decision,vision_candidate
            FROM {store._UNIT} WHERE content_digest=%s AND unit=2""", (checksum,)).fetchone()
        self.assertEqual(row[:3], ('indexed', 'validated-dossier-regions', 'uncertain consulta'))
        self.assertFalse(row[3]['literal_verified'])
        self.assertTrue(row[4]['all_unread_regions_validated'])
        self.assertEqual(row[4]['legacy_sample'], {'method': 'qwen-pixel', 'state': 'transcribed'})
        self.assertEqual([item['validation']['method'] for item in row[4]['regions']],
                         ['page-and-focused-ocr', 'focused-ocr-and-qwen'])

    def test_model_agreement_without_usable_cpu_evidence_cannot_publish(self):
        worker, checksum = self._vision_fixture(second_word=True)
        focus = [{'literal': 'uncertain', 'engine_confidence': 90}, {'issue': 'focused_ocr_did_not_read_one_word'}]
        with endpoint(transcript='misread') as (url, server), TemporaryDirectory() as directory, patch(
                'rebuild.listings.dossier_extraction_vision.focused_literal', side_effect=focus):
            self.assertEqual(worker.run_vision(self.connection, nullcontext(url), PINS, lock_root=directory,
                scope=[(checksum, 2)]), {'vision_pending': 1, 'unresolved': 1})
            self.assertEqual(server.calls.count('/api/chat'), 1)
        self.assertEqual(self._search(checksum, 'misread'), [])
        candidate = self.connection.execute(f"""SELECT vision_candidate FROM {store._UNIT}
            WHERE content_digest=%s AND unit=2""", (checksum,)).fetchone()[0]
        self.assertEqual(candidate['regions'][1]['observation']['transcript'], 'misread')
        self.assertEqual(candidate['regions'][1]['validation']['issue'], 'usable_focused_cpu_literal_absent')

    def test_interrupted_charged_crop_is_not_repeated_or_promoted(self):
        worker, checksum = self._vision_fixture(second_word=True)
        scope = [(checksum, 2)]
        task = store.claim_unit(self.connection, vision=True, scope=scope)
        evidence = store.vision_cpu_evidence(self.connection, task)
        checkpoint = {
            'policy_revision': 2, 'method': 'qwen-pixel', 'source_ocr_sha256': evidence[0]['ocr_candidate_sha256'],
            'region_count': 2, 'regions': [{'order': 0, 'validation': {'state': 'unresolved', 'issue': 'attempt_unknown'}}],
        }
        self.assertTrue(store.charge_vision(self.connection, task, evidence, checkpoint))
        self.connection.execute(f"""UPDATE {store._UNIT} SET leased_until=clock_timestamp()
            WHERE content_digest=%s AND unit=2""", (checksum,))
        focus = {'literal': 'misread', 'engine_confidence': 90}
        with TemporaryDirectory() as directory, patch(
                'rebuild.listings.dossier_extraction_vision.focused_literal', return_value=focus) as focused:
            self.assertEqual(worker.run_vision(self.connection, None, PINS, lock_root=directory, scope=scope),
                             {'unresolved': 1})
            self.assertEqual(focused.call_count, 1)
            self.assertEqual(focused.call_args.args[-1]['order'], 1)
        self.assertEqual(self._search(checksum, 'misread'), [])
        candidate = self.connection.execute(f"""SELECT vision_candidate FROM {store._UNIT}
            WHERE content_digest=%s AND unit=2""", (checksum,)).fetchone()[0]
        self.assertEqual(candidate['regions'][0], checkpoint['regions'][0])
        self.assertEqual(candidate['regions'][1]['validation']['state'], 'validated')
