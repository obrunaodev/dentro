"""Regress date-qualified archive rows and bounded source navigation."""
from datetime import date
from pathlib import Path
import tempfile
import time
from unittest import TestCase

from rebuild.listings.range_archive import inspect_archive
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


ROOT = 'https://portal.example.org/'
ARCHIVE = ROOT + 'archive'
WINDOW = date(2026, 11, 2), date(2026, 11, 8)
RULE = {'id': 'public-notices', 'navigation': [ARCHIVE], 'container': 'main#notices',
        'rows': 'li.record', 'date': 'time[itemprop=datePublished]',
        'pagination': 'a[rel=next]', 'end': 'span.last', 'empty': 'p.no-notices'}


def record(day, slug, title=None):
    return (f'<li class="record"><a href="/acts/{slug}">{title or slug}</a>'
            f'<time itemprop="datePublished" datetime="{day}"></time></li>')


def archive(*parts):
    return '<main id="notices">' + ''.join(parts) + '</main>'


class InstitutionalArchiveTests(TestCase):
    def observe(self, pages, rule=RULE):
        calls = []
        profile = {'hosts': ['portal.example.org'], 'archives': [rule]}
        pages = {ROOT: '<link rel="stylesheet" rel="preload"><a href="/archive">Archive</a>', **pages}

        def network(url, method, body, headers, limit, deadline):
            calls.append(url)
            raw = pages[url].encode('iso-8859-1')
            return Response(url, raw, 200, {'content-type': 'text/html; charset=iso-8859-1'})

        with tempfile.TemporaryDirectory() as folder:
            fetch = OfficialFetch(ROOT, profile, Path(folder), time.monotonic() + 5, network=network)
            result = inspect_archive(ROOT, WINDOW, fetch, profile)
            return result, calls, fetch.receipts

    def test_archive_recognizes_range_and_retires_next_link_at_explicit_end(self):
        second = ARCHIVE + '?page=2'
        result, calls, requests = self.observe({
            ARCHIVE: archive(record('2026-11-10', 'later'), record('2026-11-05', 'notice', 'Convocação'),
                             '<a href="?page=2" rel="next">Next</a>'),
            second: archive(record('2026-11-01', 'older'), '<span class="last">Last page</span>'),
        })
        self.assertEqual(calls, [ROOT, ARCHIVE, second])
        self.assertEqual([item['parent'] for item in requests], [None, ROOT, ARCHIVE])
        evidence, = result['archive_coverage']
        self.assertEqual(evidence['state'], 'complete')
        self.assertEqual(evidence['date_bounds'], ['2026-11-01', '2026-11-10'])
        item, = result['publications']
        self.assertEqual((item['url'], item['date'], item['title']),
                         (ROOT + 'acts/notice', '2026-11-05', 'Convocação'))
        self.assertEqual(result['gaps'], [{'reason': 'institution_archive_scope_pending', 'url': ROOT}])

    def test_empty_marker_without_date_bounds_cannot_complete(self):
        result, _, _ = self.observe({
            ARCHIVE: archive('<p class="no-notices">No notices</p><span class="last">End</span>'),
        })
        self.assertEqual(result['publications'], [])
        self.assertEqual(result['archive_coverage'][0]['reason'], 'institution_archive_window_unbounded')

    def test_missing_terminal_marker_keeps_dated_inventory_partial(self):
        result, _, _ = self.observe({
            ARCHIVE: archive(record('2026-11-01', 'older'), record('2026-11-11', 'later')),
        })
        self.assertEqual(result['archive_coverage'][0]['reason'], 'institution_archive_pagination_end_unverified')

    def test_dates_in_titles_and_conflicting_attributes_do_not_qualify(self):
        result, _, _ = self.observe({
            ARCHIVE: archive('<li class="record"><a href="/a">Earlier notice 06/11/2026</a></li>',
                             '<li class="record"><a href="/b">Notice</a>'
                             '<time itemprop="datePublished" datetime="2026-11-05" '
                             'datetime="2026-11-06"></time></li>'),
        })
        self.assertEqual(result['publications'], [])
        self.assertEqual(result['archive_coverage'][0]['undated_or_invalid_rows'], 2)

    def test_outside_pagination_preserves_dated_leads_and_stays_off_network(self):
        result, calls, _ = self.observe({
            ARCHIVE: archive(record('2026-11-05', 'notice'), '<a href="/wrong" rel="next">Next</a>'),
        })
        self.assertEqual(calls, [ROOT, ARCHIVE])
        self.assertEqual([item['url'] for item in result['publications']], [ROOT + 'acts/notice'])
        self.assertEqual(result['archive_coverage'][0]['reason'], 'institution_archive_pagination_outside_route')

    def test_reviewed_path_must_be_present_as_an_actual_link(self):
        result, calls, _ = self.observe({ROOT: '<main data-link="/archive">Archive</main>'})
        self.assertEqual(calls, [ROOT])
        self.assertEqual(result['archive_coverage'][0]['reason'], 'institution_archive_navigation_link_missing')

    def test_discovers_latest_year_and_split_caption_as_a_lead(self):
        branch = {'container': 'nav.series', 'link': 'a[href]', 'scope': ARCHIVE + '/', 'latest_year': True}
        category = {'container': 'ul.sections', 'link': 'a[href]', 'scope': ARCHIVE + '/', 'caption': 'Nomeações'}
        rule = {'id': 'appointments', 'navigation': [ARCHIVE, branch, category],
                'container': 'main#notices', 'rows': 'a[href]', 'date': 'a[href]', 'date_style': 'trailing_dmy',
                'publication_scope': ROOT + 'acts/'}
        year = ARCHIVE + '/2024'
        appointments = year + '/appointments'
        result, calls, _ = self.observe({
            ARCHIVE: '<nav class="series"><a href="/archive/2021">Older</a>'
                     '<a href="/archive/2024">Latest</a></nav>',
            year: '<ul class="sections"><li><a href="2024/appointments">Nomeações</a></li></ul>',
            appointments: archive('<a href="/acts/notice"><b>Portaria - 06/11/202</b><i>6</i></a>'),
        }, rule)
        self.assertEqual(calls, [ROOT, ARCHIVE, year, appointments])
        item, = result['publications']
        self.assertEqual((item['date'], item['kind']), ('2026-11-06', 'institution_archive_lead'))
        self.assertEqual(result['archive_coverage'][0]['reason'],
                         'institution_archive_caption_requires_publisher_confirmation')
