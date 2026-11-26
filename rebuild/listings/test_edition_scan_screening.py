"""Exercise scanned acts beneath readable letterheads using real PDF and OCR tools."""

import io
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from rebuild.listings.edition_scan_screening import DEFERRED, HELD, screen
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_directory_edition import _screen
from rebuild.listings.range_http import retain
from rebuild.listings.test_municipal_archive_referrals import pdf
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.pdf_images import _diagnostics


def mixed(sentence):
    bitmap = Image.new('RGB', (1000, 1400), 'white')
    canvas = ImageDraw.Draw(bitmap)
    font = ImageFont.truetype('DejaVuSans.ttf', 29)
    for i, line in enumerate(sentence):
        canvas.text((60, 290 + i * 60), line, font=font, fill='black')
    image = io.BytesIO()
    bitmap.save(image, format='PDF', resolution=120)
    writer = PdfWriter()
    page = writer.add_page(PdfReader(io.BytesIO(image.getvalue())).pages[0])
    page.merge_page(PdfReader(io.BytesIO(pdf(['Diario Oficial', 'Municipio de Exemplo', '25/11/2026']))).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class ScannedEditionTests(TestCase):
    def test_font_metadata_warning_only_permits_reading_a_discovery_image_inventory(self):
        font = b'Syntax Warning: Invalid Font Weight\n'
        self.assertEqual(_diagnostics(font * 2, screening=True), {'invalid_font_weight': 2})
        for output, enabled in [(font, False), (font+b'Syntax Warning: Bad image\n', True),
                                (b'Syntax Error: Invalid Font Weight\n', True)]:
            with self.assertRaises(NativeExtractionError):
                _diagnostics(output, screening=enabled)

    def test_raster_body_becomes_a_retained_search_lead_and_replays_without_ocr_budget(self):
        raw = mixed(['Concurso publico para provimento de cargos efetivos',
                     'O municipio abre inscricoes para analistas financeiros.',
                     'Os candidatos devem apresentar documento de identidade.',
                     'A prova escrita abrange conhecimentos gerais e especificos.',
                     'Consulte o calendario e os requisitos no anexo oficial.'])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            key = retain(folder, raw)
            pages = _pdf_text(raw, monotonic() + 15)
            self.assertNotIn('Concurso', pages[0])
            native = retain(folder, '\f'.join(pages).encode())
            self.assertEqual(screen(folder, key, pages, monotonic() + 30, seconds=1.9)[1]['reason'], DEFERRED)
            result = {'editions': [{}], 'publications': [], 'gaps': []}
            _screen(result, pages, 'https://example.gov.br/edition.pdf', '2026-11-25', folder, key, native, monotonic() + 45)
            self.assertEqual(result['gaps'], [])
            lead, = result['publications']
            self.assertEqual((lead['page'], lead['pdf_sha256'], lead['page_text_sha256']), (1, key, native))
            proof = lead['screening_text_sha256']
            self.assertIn('concurso publico', (folder / proof).read_text().casefold())
            self.assertEqual(result['editions'][0]['screened_pages'], {'1': proof})
            self.assertEqual(screen(folder, key, pages, monotonic() + 30, seconds=1.9)[1]['screening_text_sha256'], proof)
            (folder / proof).write_text('changed')
            self.assertEqual(screen(folder, key, pages, monotonic() + 30)[1]['reason'], HELD)

    def test_unreadable_image_under_header_stays_unresolved_and_native_pages_need_no_ocr(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for raw, expected in ((mixed(['?']), {1: {'reason': HELD}}), (pdf(['Diario Oficial']), {})):
                key = retain(folder, raw)
                pages = _pdf_text(raw, monotonic() + 15)
                self.assertEqual(screen(folder, key, pages, monotonic() + 30), expected)
