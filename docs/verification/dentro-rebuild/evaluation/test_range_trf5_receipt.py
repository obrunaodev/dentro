"""Exercise the independent evaluator's publisher-constrained TRF5 request rules."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from range_receipt import Bodies, TRF5_DIARY, TRF5_FORM, TRF5_HOME, TRF5_PROFILE, digest, request_evidence
from range_trf5_receipt import _dates


class TRF5ReceiptTest(unittest.TestCase):
    def test_receipt_evidence_accepts_multiple_form_bodies_on_the_exact_route(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            bodies = Bodies(directory)
            rows = []
            for url, parent, method, phase, selector in [
                (TRF5_PROFILE, None, 'GET', None, None),
                (TRF5_HOME, TRF5_PROFILE, 'GET', None, None),
                (TRF5_DIARY, TRF5_HOME, 'GET', 'landing', None),
                (TRF5_FORM, TRF5_DIARY, 'POST', 'months', '2026-11'),
                (TRF5_FORM, TRF5_FORM, 'POST', 'list', '2026-11'),
                (TRF5_FORM, TRF5_FORM, 'POST', 'edition', '2026-11-17:123.0/2026'),
            ]:
                raw = repr((url, phase, selector)).encode()
                checksum = digest(raw)
                (directory / checksum).write_bytes(raw)
                row = {'url': url, 'parent': parent, 'method': method, 'status': 200,
                       'cached': False, 'sha256': checksum, 'bytes': len(raw)}
                if phase:
                    row.update(trf5_phase=phase, trf5_selector=selector,
                               trf5_control='frmPesquisa:tDiarios:0:j_id67' if phase == 'edition' else None)
                rows.append(row)
            receipts, stats = request_evidence(TRF5_PROFILE, rows, bodies)
            self.assertEqual(set(receipts), {TRF5_PROFILE, TRF5_HOME})
            self.assertEqual(stats['requests'], len(rows))
            self.assertEqual(len(bodies.sizes), len(rows))
            cases = [dict(rows[-1], parent=TRF5_HOME), dict(rows[-1], trf5_control='arbitrary'),
                     dict(rows[-1], sha256=None)]
            for row in cases:
                with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'TRF5 archive request|TRF5 edition control'):
                    request_evidence(TRF5_PROFILE, [*rows[:-1], row], bodies)

    def test_legal_view_includes_boundary_and_excludes_holiday_shift(self):
        window = date(2026, 11, 16), date(2026, 11, 19)
        calendar = 2026, {date(2026, 11, 20)}
        preceding = _dates(date(2026, 11, 13), calendar, *window)
        self.assertEqual(preceding, {'available_on': '2026-11-13', 'published_on': '2026-11-16',
                                     'in_availability_window': False, 'in_publication_window': True})
        latest = _dates(date(2026, 11, 19), calendar, *window)
        self.assertEqual(latest, {'available_on': '2026-11-19', 'published_on': '2026-11-23',
                                  'in_availability_window': True, 'in_publication_window': False})
