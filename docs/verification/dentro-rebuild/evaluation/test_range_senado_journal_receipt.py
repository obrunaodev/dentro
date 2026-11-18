"""Regress independent calendar classification and journal receipt reconciliation."""
from calendar import Calendar
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from range_receipt import Bodies, digest
from range_senado_journal_receipt import (AVAILABLE, DAY, KIND, MAX_FULL_PDF, PENDING, _calendar_primary,
                                         _reconcile_claims, verify_senado_full_edition)


STAMP = date(2026, 11, 5)
DAY_TEXT = STAMP.isoformat()
LISTING = 'https://legis.senado.leg.br/diarios/resources/calendario-html'
VIEWER = 'https://legis.senado.leg.br/diarios/ver/71'
SCOPE = 'DSF and DCN edition calendars'


def _month(day_cell):
    cells = [day_cell if day == STAMP.day else f'<td class="{DAY}">{day or ""}</td>'
             for day in Calendar(firstweekday=6).itermonthdays(STAMP.year, STAMP.month)]
    return ('<table><tbody><tr>' + '</tr><tr>'.join(''.join(cells[offset:offset + 7])
                                                   for offset in range(0, len(cells), 7)) + '</tr></tbody></table>').encode()


class SenateJournalReceiptTests(TestCase):
    def test_large_full_issue_has_the_advertised_identity_and_specific_size_budget(self):
        route = '/diarios/BuscaPaginasDiario?codDiario=71&download=true'
        pdf = 'https://legis.senado.leg.br' + route
        html = f'<div id="modalDownload"><a href="{route.replace("&", "&amp;")}">Diário completo (98 MB)</a></div>'.encode()
        key = digest(html)
        edition = {'url': VIEWER, 'pdf_parent': VIEWER, 'pdf_url': pdf, 'pdf_final_url': pdf, 'id': digest(pdf.encode()),
                   'pdf_size': MAX_FULL_PDF, 'pdf_limit': MAX_FULL_PDF}
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / key).write_bytes(html)
            receipts = {VIEWER: (LISTING, key)}
            verify_senado_full_edition(edition, receipts, Bodies(directory))
            for changes in ({'pdf_limit': MAX_FULL_PDF - 1}, {'pdf_size': MAX_FULL_PDF + 1, 'pdf_limit': MAX_FULL_PDF + 1}):
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'byte budget'):
                    verify_senado_full_edition({**edition, **changes}, receipts, Bodies(directory))

    def test_available_secondary_control_and_ambiguous_href_fail_independently(self):
        one = f'<td class="{DAY} {AVAILABLE}"><div><a href="/diarios/ver/71">{STAMP.day}</a></div></td>'
        self.assertEqual(_calendar_primary(_month(one), STAMP), (71, False))
        self.assertEqual(_calendar_primary(_month(f'<td class="{DAY}">{STAMP.day}</td>'), STAMP), (None, False))
        pending = f'<td class="{DAY} {PENDING}"><div>{STAMP.day}</div></td>'
        self.assertEqual(_calendar_primary(_month(pending), STAMP), ('pending', False))
        hidden_issue = pending.replace('</div>', '<a href="/diarios/ver/71"></a></div>')
        with self.assertRaisesRegex(ValueError, 'issue link is ambiguous'):
            _calendar_primary(_month(hidden_issue), STAMP)
        for altered in (one.replace('</div>', '<button data-toggle="popover"></button></div>'),
                        one.replace('href="/diarios/ver/71"', 'href="/diarios/ver/71" href="/diarios/ver/73"')):
            with self.subTest(altered=altered), self.assertRaisesRegex(ValueError, 'issue link is ambiguous'):
                _calendar_primary(_month(altered), STAMP)
        with self.assertRaisesRegex(ValueError, 'unreviewed scripts'):
            _calendar_primary(_month(one) + b'<script>ListSpecialEditions()</script>', STAMP)

    def test_each_edition_needs_one_explicit_body_gap(self):
        days = [{'journal': journal, 'nominal_date': DAY_TEXT, 'calendar_url': LISTING} for journal in ('DSF', 'DCN')]
        item = {'journal': 'DSF', 'nominal_date': DAY_TEXT, 'id': 71, 'url': VIEWER}
        gap = {'kind': KIND, 'scope': SCOPE, 'stage': 'edition_body', 'journal': 'DSF', 'nominal_date': DAY_TEXT,
               'reason': 'senado_journal_edition_content_unscanned', 'edition_id': 71, 'url': VIEWER}
        coverage = {'scope': SCOPE, 'days': days, 'listing_urls': [LISTING], 'editions': [item]}
        result = {'window': [DAY_TEXT, DAY_TEXT], 'gaps': [gap]}
        editions, summaries = _reconcile_claims(coverage, result)
        self.assertEqual(list(editions.values()), [item])
        self.assertEqual(summaries, set())
        for gaps in ([], [gap, gap], [{**gap, 'url': LISTING}]):
            with self.subTest(gaps=gaps), self.assertRaisesRegex(ValueError, 'one unscanned body gap or a verified full PDF'):
                _reconcile_claims(coverage, {**result, 'gaps': gaps})
        with self.assertRaisesRegex(ValueError, 'account for every nominal date'):
            _reconcile_claims({**coverage, 'days': days[:1]}, result)
