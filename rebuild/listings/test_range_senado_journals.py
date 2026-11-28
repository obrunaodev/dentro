"""Regress nominal dates, issue and supplement binding, and bounded summary evidence."""
from datetime import date
import json
from pathlib import Path
import shutil
import tempfile
import time
from unittest import TestCase, skipUnless

from rebuild.transport.http import MAX_RESPONSE, Response, SourceFailure
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.publisher_rules import SENADO_JOURNAL_PDF_LIMIT
from rebuild.listings.range_senado_journals import read_senado_journal_index


ORIGIN = 'https://journal.example.org'
ROOT = ORIGIN + '/diarios/ver'
CALENDAR_SCRIPT = ORIGIN + '/diarios/js/calendario-controller-' + '1' * 32 + '.js'
VIEWER_SCRIPT = ORIGIN + '/diarios/js/pdf-viewer-facade-' + '2' * 32 + '.js'
DSF = ORIGIN + '/diarios/resources/calendario-html?mes=11&ano=2026&veiculo=5&tipo=4'
DCN = ORIGIN + '/diarios/resources/calendario-html?mes=11&ano=2026&veiculo=9&tipo=4'
WINDOW = date(2026, 11, 2), date(2026, 11, 4)
SUMMARY = ORIGIN + '/diarios/BuscaPaginasDiario?codDiario=71&seqPaginaInicial=3&seqPaginaFinal=4'
SUPPLEMENT_SUMMARY = SUMMARY.replace('codDiario=71', 'codDiario=73')
FULL_PDF = ORIGIN + '/diarios/BuscaPaginasDiario?codDiario=71&download=true'
FIXTURE = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf'
DAY_CLASS = 'sf-calendario--dia'
AVAILABLE = DAY_CLASS + '--caderno-disponivel'
SUPPLEMENT = DAY_CLASS + '--suplemento'
PENDING = DAY_CLASS + '--caderno-em-elaboracao'


def page(title, name, value):
    return f'<input id="option_calendario_{title}" type="radio" name="option_calendario_{name}" value="{value}">'


def calendar(day_three=None):
    contents = {3: day_three} if day_three else {}
    days = [contents.get(day, f'<td class="{DAY_CLASS}">{day if day < 31 else ""}</td>')
            for day in range(1, 36)]
    weeks = ['<tr>' + ''.join(days[index:index + 7]) + '</tr>' for index in range(0, len(days), 7)]
    return '<table class="w-100"><tbody>' + ''.join(weeks) + '</tbody></table>'


def edition(code, *, vehicle='DSF', primary=None, supplement=None, last=4, download=None):
    caderno = {'codigo': code, 'sglVeiculo': vehicle, 'numero': 17, 'emElaboracao': False,
               'classe': 'Suplemento' if primary else 'CadernoPrincipal', 'qtdPaginas': 2315,
               'qtdBytesArquivo': 102813337, 'paginaSumarioInicio': 3, 'paginaSumarioFim': last,
               'dataDiario': '2026-11-03T00:00:00', 'dataPublicacao': '2026-11-11T15:10:07'}
    pagination = {'quantidadePaginas': 2315, 'limitePaginasDownload': 20,
                  'sequenciaSumarioInicio': 3, 'sequenciaSumarioFim': last}
    data = {'ano': 2026, 'caderno': caderno, 'paginacao': pagination, 'tituloLongo': 'Diário oficial',
            'codigoCadernoPrincipal': primary, 'suplementos': [{'codigo': supplement}] if supplement else []}
    menu = (f'<div class="dropdown-menu" aria-labelledby="dropdownMenu1">'
            f'<a class="dropdown-item" href="/diarios/ver/{supplement}">Suplemento único</a></div>') if supplement else ''
    modal = f'<div id="modalDownload"><a href="{download}">Diário completo (98 MB)</a></div>' if download else ''
    return (f'<span id="dataPublicacao">03/11/2026</span>{menu}{modal}<button aria-label="Sumário" '
            f'data-sequencia-pagina="3" data-sequencia-pagina-final="{last}"></button>'
            f'<script>\nvar diario = {json.dumps(data)};\n</script>')


class SenateJournalTests(TestCase):
    def observe(self, overrides=None, *, integrated=False, archive_version=None):
        root = (page('veiculo_senado', 'veiculo', 5) + page('veiculo_congresso', 'veiculo', 9)
                + page('data_publicacao', 'data', 4)
                + ''.join(f'<script src="{url.removeprefix(ORIGIN)}"></script>' for url in (CALENDAR_SCRIPT, VIEWER_SCRIPT)))
        listed = f'<td class="{DAY_CLASS} {AVAILABLE} {SUPPLEMENT}"><a href="/diarios/ver/71">3</a></td>'
        pages = {
            ROOT: root,
            CALENDAR_SCRIPT: '/diarios/resources/calendario-html?mes= &ano= &veiculo= &tipo=',
            VIEWER_SCRIPT: '/diarios/BuscaPaginasDiario?codDiario= &seqPaginaInicial= &seqPaginaFinal=',
            DSF: calendar(listed), DCN: calendar(),
            ROOT + '/71': edition(71, supplement=73),
            ROOT + '/73': edition(73, primary=71),
            SUMMARY: FIXTURE.read_bytes(), SUPPLEMENT_SUMMARY: FIXTURE.read_bytes(),
        }
        if integrated:
            chamber = 'https://chamber.example.org/'
            bulletin, script = chamber + 'archive', chamber + 'calendar.js'
            pages.update({
                chamber: f'<a href="{bulletin}">Boletim</a><a href="{ROOT}">Diários</a>',
                bulletin: '<script src="/calendar.js"></script>',
                script: 'const endpoint = "/calendar?diaSelecionado=";',
            })
            for day in range(2, 5):
                pages[f'{chamber}calendar?diaSelecionado=2026-11-{day:02}'] = '{"resultado":[],"quantidadeTotal":0}'
        pages.update(overrides or {})

        def network(url, method, body, headers, limit, deadline):
            raw = pages[url]
            content = 'application/pdf' if isinstance(raw, bytes) else 'text/html'
            return Response(url, raw if isinstance(raw, bytes) else raw.encode(), 200, {'content-type': content})

        with tempfile.TemporaryDirectory() as folder:
            deadline = time.monotonic() + 10
            if integrated:
                from rebuild.listings.date_range import observe

                scope = 'Official legislative journals'
                profile = {'adapter': 'portal', 'hosts': ['chamber.example.org', 'journal.example.org'],
                           'protocol': 'daily-bulletin-calendar', 'navigation': [bulletin], 'script': '/calendar.js',
                           'index_path': '/calendar', 'archive_scope': 'Prior bulletin coverage',
                           'supplements': [{'protocol': 'senado-journal-index', 'navigation': [ROOT],
                                            'archive_scope': scope}]}
                if archive_version is not None:
                    profile['archive_receipt_version'] = archive_version
                task = ({'id': 'federal-legislative'}, chamber, profile, WINDOW[0])
                result = observe(task, WINDOW, Path(folder), {}, deadline,
                                 fetch_class=lambda *args, **options: OfficialFetch(*args, **options, network=network))
                return result, {receipt['url']: receipt for receipt in result['requests']}
            fetch = OfficialFetch(ROOT, {'hosts': ['journal.example.org']}, Path(folder), deadline, network=network)
            result = read_senado_journal_index(ROOT, WINDOW, fetch, deadline)
            return result, {receipt['url']: receipt for receipt in fetch.receipts}

    def test_reader_starts_only_from_the_qualified_root(self):
        with tempfile.TemporaryDirectory() as folder:
            other_origin = 'https://other.example.org'
            profile = {'hosts': ['journal.example.org', 'other.example.org']}
            deadline = time.monotonic() + 10
            fetch = OfficialFetch(ROOT, profile, Path(folder), deadline)
            with self.assertRaisesRegex(SourceFailure, 'unverified_source_edge'):
                read_senado_journal_index(other_origin + '/diarios/ver', WINDOW, fetch, deadline)
            with self.assertRaisesRegex(SourceFailure, 'senado_journal_root_unqualified'):
                read_senado_journal_index(ROOT + '/71', WINDOW, fetch, deadline)
            self.assertEqual(fetch.requests, 0)

    @skipUnless(shutil.which('pdfinfo'), 'native PDF checker unavailable')
    def test_calendar_dates_and_summary_receipts_remain_separate(self):
        result, receipts = self.observe()
        self.assertEqual(result['gaps'], [])
        self.assertEqual([(item['journal'], item['nominal_date'], item['edition_ids']) for item in result['days']], [
            ('DSF', '2026-11-02', []), ('DSF', '2026-11-03', [71, 73]), ('DSF', '2026-11-04', []),
            ('DCN', '2026-11-02', []), ('DCN', '2026-11-03', []), ('DCN', '2026-11-04', []),
        ])
        issue, supplement = result['editions']
        self.assertEqual(issue['nominal_date'], '2026-11-03')
        self.assertEqual(issue['source_publication_timestamp'], '2026-11-11T15:10:07')
        self.assertEqual(issue['edition_pages'], 2315)
        self.assertEqual(issue['summary']['pages'], 2)
        self.assertEqual(issue['summary']['sha256'], receipts[SUMMARY]['sha256'])
        self.assertEqual(supplement['primary_id'], 71)
        self.assertEqual(receipts[ROOT + '/73']['parent'], ROOT + '/71')
        self.assertEqual(receipts[SUPPLEMENT_SUMMARY]['parent'], ROOT + '/73')
        self.assertEqual(len(receipts), 9)

    def test_failed_journal_month_preserves_other_journals(self):
        for body in ('<table class="w-100"><tbody></tbody></table>',
                     calendar() + '<script>ListSpecialEditions()</script>'):
            with self.subTest(body=body[-75:]):
                result, _ = self.observe({DSF: body})
                self.assertEqual({(gap['journal'], gap['stage']) for gap in result['gaps']}, {('DSF', 'calendar')})
                self.assertEqual(len(result['gaps']), 3)
                self.assertEqual({item['journal'] for item in result['days']}, {'DCN'})

    def test_pending_and_mismatched_issues_cannot_support_absence(self):
        pending = f'<td class="{DAY_CLASS} {PENDING}"><div>3</div></td>'
        result, receipts = self.observe({DCN: calendar(pending), ROOT + '/73': edition(73, vehicle='DCN', primary=71)})
        self.assertEqual([(gap['journal'], gap['reason']) for gap in result['gaps']], [
            ('DSF', 'senado_journal_edition_identity_mismatch'),
            ('DCN', 'senado_journal_edition_in_preparation'),
        ])
        self.assertEqual(result['gaps'][1]['stage'], 'publication_pending')
        self.assertEqual(result['gaps'][1]['calendar_sha256'], receipts[DCN]['sha256'])
        self.assertEqual(len(result['days']), 4)
        self.assertEqual(result['editions'], [])
        self.assertNotIn(SUMMARY, receipts)

    def test_calendar_cell_with_unreviewed_control_cannot_support_absence(self):
        controlled = f'<td class="{DAY_CLASS}" onclick="ListSpecialEditions()">3</td>'
        result, _ = self.observe({DSF: calendar(controlled)})
        gap, = result['gaps']
        self.assertEqual((gap['journal'], gap['stage']), ('DSF', 'edition_inventory'))
        self.assertEqual(len(result['days']), 5)

    def test_pending_cell_with_hidden_edition_link_is_not_qualified_pending(self):
        pending = f'<td class="{DAY_CLASS} {PENDING}"><div>3<a href="/diarios/ver/99"></a></div></td>'
        result, receipts = self.observe({DCN: calendar(pending)})
        gap, = result['gaps']
        self.assertEqual((gap['stage'], gap['reason']), ('edition_inventory', 'senado_journal_day_inventory_unqualified'))
        self.assertNotIn(ROOT + '/99', receipts)

    def test_full_pdf_requires_one_exact_viewer_link_and_respects_size_limit(self):
        download = FULL_PDF.removeprefix(ORIGIN).replace('&', '&amp;')
        result, receipts = self.observe({ROOT + '/71': edition(71, supplement=73, download=download)}, integrated=True)
        gap = next(gap for gap in result['gaps'] if gap.get('edition_id') == 71 and gap['stage'] == 'edition_body')
        self.assertEqual(gap['reason'], 'senado_journal_edition_exceeds_response_limit')
        self.assertNotIn(FULL_PDF, receipts)
        wrong = download.replace('codDiario=71', 'codDiario=73')
        result, receipts = self.observe({ROOT + '/71': edition(71, supplement=73, download=wrong)}, integrated=True)
        issue = result['archive_coverage'][3]['editions'][0]
        self.assertIsNone(issue['full_pdf_url'])
        self.assertNotIn(FULL_PDF, receipts)

    def test_larger_pdf_budget_accepts_only_the_exact_official_issue_edge(self):
        entry = 'https://legis.senado.leg.br/diarios/ver/301'
        download = 'https://legis.senado.leg.br/diarios/BuscaPaginasDiario?codDiario=301&download=true'
        calls = []

        def network(url, method, body, headers, limit, deadline):
            calls.append((url, limit))
            return Response(url, b'body', 200, {})

        with tempfile.TemporaryDirectory() as folder:
            fetch = OfficialFetch(entry, {'hosts': ['legis.senado.leg.br']}, Path(folder), time.monotonic() + 2,
                                  network=network)
            fetch(entry)
            for target in (download.replace('301', '302'), download.replace('download=true', 'download=false')):
                with self.subTest(target=target), self.assertRaisesRegex(SourceFailure, 'invalid_response_budget'):
                    fetch(target, parent=entry, limit=MAX_RESPONSE + 1)
            with self.assertRaisesRegex(SourceFailure, 'invalid_response_budget'):
                fetch(download, parent=entry, limit=SENADO_JOURNAL_PDF_LIMIT + 1)
            fetch(download, parent=entry, limit=SENADO_JOURNAL_PDF_LIMIT)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[-1], (download, SENADO_JOURNAL_PDF_LIMIT))

    def test_unadvertised_supplement_link_blocks_edition_inventory(self):
        html = edition(71, supplement=73).replace('/diarios/ver/73', '/diarios/ver/79')
        result, receipts = self.observe({ROOT + '/71': html})
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['senado_journal_supplement_links_mismatch'])
        self.assertNotIn(ROOT + '/73', receipts)

    def test_ambiguous_main_and_supplement_anchor_href_are_rejected(self):
        duplicate = (f'<td class="{DAY_CLASS} {AVAILABLE} {SUPPLEMENT}">'
                     '<a href="/diarios/ver/71" href="/diarios/ver/79">3</a></td>')
        result, receipts = self.observe({DSF: calendar(duplicate)})
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['senado_journal_edition_link_ambiguous'])
        self.assertNotIn(ROOT + '/71', receipts)
        html = edition(71, supplement=73).replace('href="/diarios/ver/73"', 'href="/diarios/ver/73" href="/diarios/ver/79"')
        result, receipts = self.observe({ROOT + '/71': html})
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['senado_journal_supplement_link_ambiguous'])
        self.assertNotIn(ROOT + '/73', receipts)

    def test_available_cell_with_an_extra_control_reports_gap(self):
        controlled = (f'<td class="{DAY_CLASS} {AVAILABLE} {SUPPLEMENT}">'
                      '<div><a href="/diarios/ver/71">3</a><button data-toggle="popover"></button></div></td>')
        result, receipts = self.observe({DSF: calendar(controlled)})
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['senado_journal_calendar_secondary_affordance'])
        self.assertNotIn(ROOT + '/71', receipts)

    @skipUnless(shutil.which('pdfinfo'), 'native PDF checker unavailable')
    def test_range_dispatch_keeps_journal_index_outside_pdf_and_publications(self):
        result, receipts = self.observe(integrated=True)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['editions'], [])
        self.assertEqual(result['publications'], [])
        self.assertEqual(result['attachments'], [])
        self.assertEqual([row['edition_count'] for row in result['archive_coverage'][:3]], [0, 0, 0])
        journal = result['archive_coverage'][3]
        self.assertEqual(journal['kind'], 'senado_journal_index')
        self.assertEqual(len(journal['days']), 6)
        self.assertEqual(journal['editions'][0]['summary']['pages'], 2)
        self.assertEqual([(gap['stage'], gap['edition_id']) for gap in result['gaps']],
                         [('edition_body', 71), ('edition_body', 73)])
        self.assertEqual(receipts[ROOT]['parent'], 'https://chamber.example.org/')

    def test_range_dispatch_requires_a_retained_official_journal_link(self):
        chamber = 'https://chamber.example.org/'
        result, receipts = self.observe({chamber: '<a href="/archive">Boletim</a>'}, integrated=True)
        self.assertNotIn(ROOT, receipts)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual([row['edition_count'] for row in result['archive_coverage']], [0, 0, 0])
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['institution_archive_navigation_link_missing'])

    def test_versioned_root_failure_records_each_nominal_journal_day(self):
        chamber = 'https://chamber.example.org/'
        result, receipts = self.observe({chamber: '<a href="/archive">Boletim</a>'}, integrated=True, archive_version=1)
        self.assertNotIn(ROOT, receipts)
        self.assertEqual(result['archive_receipt_version'], 1)
        self.assertEqual([(gap['journal'], gap['nominal_date'], gap['stage']) for gap in result['gaps']], [
            (journal, f'2026-11-{day:02}', 'navigation') for journal in ('DSF', 'DCN') for day in range(2, 5)])

    @skipUnless(shutil.which('pdfinfo'), 'native PDF checker unavailable')
    def test_wrong_summary_page_count_and_mime_keep_edition_inventory(self):
        wider_summary = SUMMARY.replace('seqPaginaFinal=4', 'seqPaginaFinal=5')
        result, _ = self.observe({ROOT + '/71': edition(71, supplement=73, last=5),
                                  wider_summary: FIXTURE.read_bytes(), SUPPLEMENT_SUMMARY: '<p>unavailable</p>'})
        self.assertEqual([gap['reason'] for gap in result['gaps']], [
            'senado_journal_summary_page_count_mismatch', 'senado_journal_summary_not_pdf',
        ])
        self.assertEqual(len(result['days']), 6)
        self.assertEqual([item['id'] for item in result['editions']], [71, 73])
        self.assertTrue(all('summary' not in item for item in result['editions']))
