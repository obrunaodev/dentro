"""Regress institution coverage when the date, inventory, or path is ambiguous."""
from calendar import monthrange
from datetime import date
import json
from pathlib import Path
import tempfile
import time
from unittest import TestCase

from rebuild.listings.date_range import observe
from rebuild.listings.range_calendars import scan_calendar
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_registry import scan_registry


ROOT = 'https://instituicao.example.org/'
DAY = date(2024, 2, 8)
ENTRY = ROOT + 'boletim'
SCRIPT = ROOT + 'calendar.js'
DAILY = ROOT + 'calendar?diaSelecionado=2024-02-08'
MONTHLY = ROOT + 'month?mes=2&ano=2024'
EXTRAS = ROOT + 'extra?dia=8&mes=2&ano=2024'
PDF = ROOT + 'publicacao.pdf'
SUPPLEMENT = ROOT + 'suplemento.pdf'
PORTAL = {'id': 'fixture-office', 'kind': 'institution_portal', 'scope': 'test', 'branch': 'legislative'}
PROFILE = {'adapter': 'portal', 'hosts': ['instituicao.example.org'], 'navigation': [ENTRY],
           'protocol': 'daily-bulletin-calendar', 'script': '/calendar.js', 'index_path': '/calendar',
           'archive_scope': 'Official bulletin and supplements'}
ROSTER = {'scope': 'Directory members', 'navigation': [], 'container': 'section#roster', 'members': 'a',
          'url_pattern': r'https?://[^ ]+'}


def _documents(total=5, day=DAY):
    return json.dumps({'quantidadeTotal': total, 'resultado': [
        {'data': day.isoformat(), 'pagina': 1, 'totalPaginas': 2, 'tipo': 'Boletim', 'url': PDF + '#page=1'},
        {'data': day.isoformat(), 'pagina': 1, 'totalPaginas': 3, 'tipo': 'Suplemento', 'url': SUPPLEMENT},
    ]})


def _month(controls='BuscaCalendario(1, 2024);', missing=None):
    cells = [f'<td><div class="data_vazia">{number}</div></td>'
             for number in range(1, monthrange(DAY.year, DAY.month)[1] + 1)]
    cells[DAY.day - 1] = '<td onclick="BuscaDiarios(\'8\', \'2\', \'2024\');"><a href="#">8</a></td>'
    if missing is not None:
        cells.pop(missing - 1)
    return f'<input class="btn_proximo" onclick="{controls}"><table class="tabela_calendario"><tr>' + ''.join(cells) + '</tr></table>'


class InstitutionalRangeTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.calls = []
        self.pages = {
            ROOT: f'<a href="{ENTRY}">Boletim</a><section id="roster"><a href="http://outra.example.org/">Autarquia</a></section>',
            ENTRY: '<script src="/calendar.js"></script>',
            SCRIPT: 'const url = `/calendar?diaSelecionado=${day}`;',
            DAILY: _documents(),
        }

    def _network(self, url, method, body, headers, limit, deadline):
        self.calls.append(url)
        return Response(url, self.pages[url].encode(), 200, {'content-type': 'text/html; charset=utf-8'})

    def _fetch(self, profile=PROFILE, observer_args=None):
        args = observer_args or (ROOT, profile, self.path, time.monotonic() + 10)
        return OfficialFetch(*args, network=self._network)

    def test_daily_inventory_uses_document_dates_and_count(self):
        result = scan_calendar(ROOT, (DAY, DAY), self._fetch(), PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([edition['pdf_url'] for edition in result['editions']], [PDF, SUPPLEMENT])
        self.assertEqual(result['archive_coverage'][0]['edition_count'], 2)
        self.assertEqual(self.calls, [ROOT, ENTRY, SCRIPT, DAILY])
        for value, error in [(_documents(total=6), 'incomplete_daily_bulletin_index'),
                             (_documents(day=date(2024, 2, 9)), 'unqualified_daily_bulletin_row')]:
            self.pages[DAILY] = value
            result = scan_calendar(ROOT, (DAY, DAY), self._fetch(), PROFILE)
            self.assertEqual(result['gaps'][0]['reason'], error)
            self.assertEqual(result['archive_coverage'], [])

    def test_month_inventory_honors_empty_days_and_multiple_editions(self):
        profile = {**PROFILE, 'protocol': 'edition-month-calendar', 'index_path': '/month', 'day_path': '/extra'}
        self.pages.update({ENTRY: '<script>const routes=["month", "extra"];</script>', MONTHLY: _month(),
                           EXTRAS: "<a class=lista_diario onclick=\"AbreDiario('/publicacao.pdf');\">Normal</a>"
                                   "<a class=lista_diario onclick=\"AbreDiario('/suplemento.pdf');\">Extra</a>"})
        result = scan_calendar(ROOT, (date(2024, 2, 7), DAY), self._fetch(profile), profile)
        self.assertEqual([row['edition_count'] for row in result['archive_coverage']], [0, 2])
        self.assertEqual([row['pdf_parent'] for row in result['editions']], [EXTRAS, EXTRAS])
        for invalid, error in [(_month('BuscaCalendario(5, 2024);'), 'edition_calendar_month_mismatch'),
                               (_month(missing=21), 'incomplete_edition_calendar_month')]:
            self.pages[MONTHLY] = invalid
            result = scan_calendar(ROOT, (DAY, DAY), self._fetch(profile), profile)
            self.assertEqual(result['gaps'][0]['reason'], error)

    def test_failed_calendar_does_not_discard_verified_directory(self):
        self.pages[ENTRY] = '<title>Replacement page</title>'
        profile = {**PROFILE, 'directory': ROSTER}
        result = observe((PORTAL, ROOT, profile, DAY), (DAY, DAY), self.path, {}, time.monotonic() + 10,
                         fetch_class=lambda *args, **_: self._fetch(observer_args=args))
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['registry_rows'], 1)
        self.assertEqual(result['directory_coverage']['members'], [{'url': 'http://outra.example.org/', 'name': 'Autarquia'}])
        self.assertEqual({gap['reason'] for gap in result['gaps']},
                         {'calendar_script_not_linked', 'member_publication_archives_unqualified'})
        self.assertNotIn('http://outra.example.org/', self.calls)

    def test_month_failure_is_shared_across_requested_dates(self):
        profile = {**PROFILE, 'protocol': 'edition-month-calendar', 'index_path': '/month', 'day_path': '/extra'}
        self.pages.update({ENTRY: '<script>const routes=["month", "extra"];</script>', MONTHLY: _month(missing=21)})
        result = scan_calendar(ROOT, (date(2024, 2, 7), DAY), self._fetch(profile), profile)
        self.assertEqual(self.calls.count(MONTHLY), 1)
        self.assertEqual([gap['date'] for gap in result['gaps']], ['2024-02-07', '2024-02-08'])

    def test_missing_roster_no_cover(self):
        self.pages[ROOT] = '<a href="/">Directory navigation only</a>'
        with self.assertRaisesRegex(ValueError, 'institution_roster_container_unrecognized'):
            scan_registry(ROOT, self._fetch(), ROSTER)
