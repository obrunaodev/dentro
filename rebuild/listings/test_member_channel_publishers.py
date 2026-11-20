"""Exercise proof-scoped publisher enrollment and independent date-window coverage."""
from copy import deepcopy
from datetime import date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.institutions.source import canonical, digest
from rebuild.listings.date_range import roots_and_profiles, run_identity
from rebuild.listings.daily_store import enroll
from rebuild.listings.member_channel_publishers import (
    CNJ_ROOT, MG_PUBLISHER, MG_ROOT, TRF6_PROFILE, mg_route_snapshot, trf6_route_snapshot,
)
from rebuild.listings.member_channels import institution_id, record_route_observation
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_http import Response
from rebuild.listings.range_member_channels import scheduled_mg_routes
from rebuild.listings.range_store import commit
from rebuild.listings.range_trf6_notices import HOME, LEGACY_NOTICES, NOTICES, PUBLICATIONS, scan_trf6_notices
from rebuild.listings.runner import connect
from rebuild.listings.test_daily_local_openings import DAY, mg_fixture, receipt


ISSUER = 'Fundação Municipal Permanente'
MEMBER = {'name': ISSUER + ' – FMP', 'url': 'https://www.mg.gov.br/instituicao_unidade/fmp'}
OTHER = {'name': ISSUER + ' Auxiliar', 'url': 'https://www.mg.gov.br/instituicao_unidade/outra'}


class PublisherEvidenceTests(TestCase):
    def test_mg_opening_enrolls_only_unique_matching_issuer(self):
        payload, bodies, _ = mg_fixture()
        snapshot = mg_route_snapshot([MEMBER, OTHER], {}, payload, bodies)
        self.assertEqual(snapshot['state'], 'verified')
        route, = snapshot['routes']
        self.assertEqual(route['institution_id'], institution_id(MG_ROOT, MEMBER))
        opening, = route['selector']['openings']
        self.assertEqual((opening['issuer'], opening['pages']), (ISSUER, [1, 2]))
        self.assertEqual(snapshot['evidence']['unmatched_openings'], [])

        duplicate = {**OTHER, 'name': ISSUER + ' — FP'}
        ambiguous = mg_route_snapshot([MEMBER, duplicate], {}, payload, bodies)
        self.assertEqual(ambiguous['routes'], [])
        self.assertEqual(ambiguous['evidence']['unmatched_openings'], [opening])
        tampered = mg_route_snapshot([MEMBER], {}, payload, {next(iter(bodies)): b'invalid archive'})
        self.assertEqual((tampered['state'], tampered['routes']), ('unavailable', []))

    def test_mg_does_not_match_conflicting_printed_acronym(self):
        payload, bodies, _ = mg_fixture(publisher_heading=True)
        conflict = {**OTHER, 'name': ISSUER + ' - OUTRA'}
        snapshot = mg_route_snapshot([MEMBER, conflict], {}, payload, bodies)
        self.assertEqual([row['institution_id'] for row in snapshot['routes']], [institution_id(MG_ROOT, MEMBER)])
        snapshot = mg_route_snapshot([conflict], {}, payload, bodies)
        self.assertEqual(snapshot['routes'], [])
        self.assertEqual(len(snapshot['evidence']['unmatched_openings']), 1)

    def test_trf6_route_and_partial_window_are_independent_and_chain_is_replayed(self):
        charter = HOME + 'carta-de-servicos-trf6/'
        library = 'https://portal.trf1.jus.br/dspace/handle/123/'
        markup = {
            TRF6_PROFILE: f'<ul class="elementor-icon-list-items"><a href="{HOME}">'
                          '<i class="fa-atlas"></i>Portal</a></ul>',
            HOME: f'<a href="{charter}">Carta de Serviços</a>',
            charter: f'<a href="{PUBLICATIONS}">Publicações</a>',
            PUBLICATIONS: f'<a href="{NOTICES}">Atos Administrativos Editais</a>',
            NOTICES: ('<figure class="wp-block-table"><table><tr><td>Data da Publicação</td><td>Ato</td></tr>'
                      f'<tr><td>21/03/2025</td><td><a href="{library}105">Ato datado</a></td></tr>'
                      f'<tr><td></td><td><a href="{library}106">Ato sem data</a></td></tr></table></figure>'),
            LEGACY_NOTICES: ('<table><tr><td>Data da Publicação</td><td>Ato</td></tr>'
                             f'<tr><td>19/03/2025</td><td><a href="{library}107">Outro ato</a></td></tr></table>'),
        }
        payload = {'root_url': TRF6_PROFILE, 'requests': [], 'archive_coverage': [], 'publications': [], 'gaps': []}
        day = date.fromisoformat(DAY)
        bodies = {}

        def read(url, *, parent=None):
            raw = markup[url].encode()
            row = receipt(url, parent, raw)
            payload['requests'].append(row)
            bodies[row['sha256']] = raw
            return Response(url, raw, 200, {'content-type': 'text/html'})

        read(TRF6_PROFILE)
        scan_trf6_notices(read(HOME, parent=TRF6_PROFILE), (day, day), read, payload)
        _, _, profile = roots_and_profiles(ROOTS, PROFILES, [CNJ_ROOT])[0]
        member = {'url': TRF6_PROFILE, 'name': 'TRF6'}

        def snapshot(source):
            return trf6_route_snapshot(member, profile, source, bodies, (day, day), {})

        route = snapshot(payload)
        self.assertEqual(route['state'], 'verified')
        self.assertEqual(route['routes'], [{'institution_id': institution_id(CNJ_ROOT, member),
                                           'selector': {'index_url': NOTICES}}])
        self.assertEqual(route['evidence']['index']['status'], 'partial')
        self.assertEqual(route['evidence']['publications_in_window'], 1)
        forged = deepcopy(payload)
        forged['archive_coverage'][0]['status'] = 'qualified'
        self.assertEqual(snapshot(forged)['state'], 'unavailable')
        forged = deepcopy(payload)
        notice_request, = (row for row in forged['requests'] if row['url'] == NOTICES)
        notice_request['parent'] = HOME
        self.assertEqual(snapshot(forged)['state'], 'unavailable')

        payload = {**payload, 'requests': payload['requests'][:2], 'archive_coverage': [], 'publications': [], 'gaps': []}
        scan_trf6_notices(Response(HOME, markup[HOME].encode(), 200, {}), (day, day), read, payload,
                          inventory_version=1)
        previous = snapshot(payload)
        self.assertEqual(previous['state'], 'verified')
        self.assertNotIn('inventory_version', previous['evidence']['index'])


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class PublisherCheckpointTests(TestCase):
    def test_schedule_uses_exact_companion_day_and_fences_the_publisher_retry(self):
        connection = self.enterContext(connect())
        work = Path(self.enterContext(TemporaryDirectory()))
        bodies = work / 'bodies'
        bodies.mkdir()
        day = date.fromisoformat(DAY)
        observed = day + timedelta(days=1)
        window = day, day
        tasks = {}
        runs = {}
        schedules = []
        self.addCleanup(connection.execute, 'DELETE FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=ANY(%s)',
                        (schedules,))
        for metadata, url, profile in roots_and_profiles(ROOTS, PROFILES, [MG_ROOT, MG_PUBLISHER]):
            root = {**metadata, 'scope': 'publisher checkpoint fixture ' + uuid4().hex}
            key = root['id']
            task = tasks[key] = root, url, profile
            schedules.append(enroll(connection, 'range', key, dict(root=root, url=url, profile=profile, lookback=1), observed))
            runs[key] = run_identity([task], window, 'daily-' + observed.isoformat())

        def save(key, attempt, payload):
            task = tasks[key]
            value = {**payload, 'root': task[0], 'root_url': task[1], 'adapter': task[2]['adapter'],
                     'day': DAY, 'window': [DAY, DAY]}
            return commit(connection, runs[key], key, day, attempt, digest(canonical([*task, DAY])), value)

        roster_url = tasks[MG_ROOT][1]
        raw = ('<div class="view-id-estrutura_do_governo"><div class="title-estrutura-governamental">'
               f'<a href="{MEMBER["url"]}">{MEMBER["name"]}</a></div></div>').encode()
        result = receipt(roster_url, None, raw)
        (bodies / result['sha256']).write_bytes(raw)
        roster = save(MG_ROOT, 2, {'state': 'partial', 'requests': [result], 'directory_coverage': {
            'url': roster_url, 'sha256': result['sha256'], 'scope': tasks[MG_ROOT][2]['directory']['scope'],
            'members': [MEMBER],
        }})
        self.assertEqual(scheduled_mg_routes(connection, observed, work)['state'], 'awaiting_counterpart')
        journal, archived, _ = mg_fixture()
        for checksum, raw in archived.items():
            (bodies / checksum).write_bytes(raw)
        prior = save(MG_PUBLISHER, 1, journal)
        self.assertEqual(scheduled_mg_routes(connection, observed, work)['state'], 'awaiting_counterpart')
        latest = save(MG_PUBLISHER, 2, journal)
        expected = {'state': 'verified', 'routes': 1, 'publication_day': DAY}
        self.assertEqual(scheduled_mg_routes(connection, observed, work), expected)
        self.assertEqual(scheduled_mg_routes(connection, observed, work), expected)
        actual = connection.execute('''SELECT roster_receipt, snapshot->'evidence'->'publisher_checkpoint'->>'receipt'
            FROM public.dentro_iaia_member_route_observation WHERE roster_run=%s''', (runs[MG_ROOT],)).fetchall()
        self.assertEqual(actual, [(roster[2], latest[2])])
        with self.assertRaisesRegex(ValueError, 'publisher checkpoint is no longer current'):
            record_route_observation(connection, runs[MG_ROOT], MG_ROOT, day, roster, 'stale-publisher', {},
                                     publisher=(runs[MG_PUBLISHER], MG_PUBLISHER, day, prior))
