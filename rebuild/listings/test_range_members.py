"""Exercise official roster enrollment and member-scoped discovery at the I/O boundary."""
from datetime import date
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.institutions.source import digest
from rebuild.listings.date_range import run
from rebuild.listings.range_http import OfficialFetch, Response
from rebuild.listings.range_member_archive import scan_member
from rebuild.listings.range_members import _retained_roster, transient_members
from rebuild.listings.runner import connect


SEED = 'https://www.example.gov.br/orgao'
ARCHIVE = SEED + '/concursos'
DAY = date(2026, 11, 4)
RULE = {'official_suffixes': ['gov.br'], 'shared_hosts': ['www.example.gov.br']}
PROFILE = {'hosts': ['www.example.gov.br'], 'member_source': {'member_url': SEED}, 'member_discovery': RULE}


class MemberArchiveTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.calls = []
        self.responses = {}

    def _fetch(self, seed, profile):
        def network(url, method, body, headers, limit, deadline):
            self.calls.append(url)
            return Response(url, self.responses[url], 200, {'content-type': 'text/html; charset=utf-8'})
        return OfficialFetch(seed, profile, self.directory, time.monotonic() + 10, network=network)

    def test_shared_portal_drops_sibling_members_and_keeps_explicit_dates(self):
        self.responses = {SEED: b'<a href="/outro/concursos">Concursos P\xc3\xbablicos</a>'
                         b'<a href="/orgao/concursos">Concursos P\xc3\xbablicos</a>',
                          ARCHIVE: b'<h1>Concursos P\xc3\xbablicos</h1><div class="paragraph"><a href="/orgao/concursos/novo">Concurso atual</a>'
                          b'<time itemprop="datePublished" datetime="2026-11-04"></time></div>'
                          b'<div class="paragraph"><a href="/orgao/concursos/velho">Concurso antigo 04/11/2026</a>'
                          b'<time itemprop="dateModified" datetime="2026-11-04"></time></div>',
                          ARCHIVE + '/novo': b'<p>Edital</p>', ARCHIVE + '/velho': b'<p>Edital anterior</p>'}
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertNotIn('https://www.example.gov.br/outro/concursos', self.calls)
        self.assertEqual([x['url'] for x in found['publications']], [ARCHIVE + '/novo'])
        self.assertEqual(found['archive_coverage'][0]['archive_urls'], [ARCHIVE])
        self.assertEqual(found['gaps'][-1]['reason'], 'member_archive_window_unqualified')

    def test_dedicated_profile_field_can_authorize_official_link_only(self):
        profile = {**PROFILE, 'member_discovery': {**RULE, 'homepage': {'container': 'div.site-oficial'}}}
        official = 'https://orgao.example.gov.br/'
        self.responses = {SEED: '<div class="site-oficial"><a href="https://wrong.example.org/">Other</a>'
                          '<a href="https://orgao.example.gov.br/">Portal</a></div>'.encode(),
                          official: b'<p>Official site</p>'}
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
        self.assertEqual(self.calls, [SEED, official])
        self.assertEqual(found['archive_coverage'][0]['scope'], official)
        self.assertEqual(found['gaps'][-1]['reason'], 'member_archive_not_discovered')

    def test_same_portal_site_field_can_enroll_its_member_path(self):
        profile = {**PROFILE, 'member_discovery': {**RULE, 'homepage': {'container': 'div.site-oficial'}}}
        card = 'https://www.example.gov.br/directory/orgao'
        self.responses = {card: f'<div class="site-oficial"><a href="{SEED}">Portal</a>'
                                '<a href="/directory/outro">Outra ficha</a></div>'.encode(),
                          SEED: b'<a href="/outro/concursos">Concursos</a><a href="/orgao/concursos">Concursos</a>',
                          ARCHIVE: b'<h1>Concursos</h1>'}
        found = scan_member(card, (DAY, DAY), self._fetch(card, profile), profile)
        self.assertEqual(self.calls, [card, SEED, ARCHIVE])
        self.assertEqual(found['archive_coverage'][0]['scope'], SEED)

    def test_subdomain_root_may_redirect_to_its_matching_portal_segment(self):
        profile = {**PROFILE, 'member_discovery': {**RULE, 'homepage': {'container': 'div.site-oficial'}}}
        card = 'https://www.example.gov.br/directory/orgao'
        alias = 'https://www.orgao.example.gov.br/'
        endpoints = {card: (200, {}, f'<div class="site-oficial"><a href="{alias}">Portal</a></div>'.encode()),
                     alias: (302, {'location': SEED}, b''), SEED: (200, {}, b'<h1>Concursos</h1>')}

        def network(url, method, body, headers, limit, deadline):
            status, response_headers, raw = endpoints[url]
            return Response(url, raw, status, response_headers)

        fetch = OfficialFetch(card, profile, self.directory, time.monotonic() + 10, network=network)
        self.assertEqual(scan_member(card, (DAY, DAY), fetch, profile)['archive_coverage'][0]['scope'], SEED)
        sibling = 'https://www.example.gov.br/outro'
        endpoints.update({alias: (302, {'location': sibling}, b''), sibling: (200, {}, b'<h1>Concursos</h1>')})
        fetch = OfficialFetch(card, profile, self.directory, time.monotonic() + 10, network=network)
        result = scan_member(card, (DAY, DAY), fetch, profile)
        self.assertEqual(result['gaps'][0]['reason'], 'member_homepage_redirect_unverified')

    def test_agency_profile_does_not_inherit_parent_archives_or_cultural_contests(self):
        profile = {**PROFILE, 'member_discovery': {**RULE, 'homepage': {'container': 'div.site-oficial'}}}
        official = 'https://orgao.example.gov.br/unidades/conselho/'
        self.responses = {SEED: f'<div class="site-oficial"><a href="{official}">Portal</a></div>'.encode(),
                          official: b'<a href="/concursos">Concursos</a>'
                          b'<a href="concurso-literario">Concurso literario</a>'}
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
        self.assertEqual(self.calls, [SEED, official])
        self.assertEqual(found['archive_coverage'][0]['archive_urls'], [])

    def test_historical_roster_cannot_add_a_link_missing_from_its_body(self):
        raw = b'<div id="members"><a href="/orgao">Agency</a></div>'
        key = digest(raw)
        url = 'https://www.example.gov.br/directory'
        (self.directory / key).write_bytes(raw)
        receipts = [{'url': url, 'status': 200, 'sha256': key}]
        rule = {'scope': 'agency directory', 'container': 'div#members', 'members': 'a',
                'url_pattern': r'https://www\.example\.gov\.br/[^ ]+'}
        expected = {'scope': rule['scope'], 'url': url, 'sha256': key,
                    'members': [{'url': SEED, 'name': 'Agency'}]}
        self.assertEqual(_retained_roster(expected, receipts, rule, self.directory), expected['members'])
        tampered = {**expected, 'members': [{'url': 'https://invented.example.org/', 'name': 'Agency'}]}
        with self.assertRaisesRegex(ValueError, 'claims differ'):
            _retained_roster(tampered, receipts, rule, self.directory)

    @skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
    def test_transient_one_attempt_does_not_repeat_structural_gaps(self):
        names = ('transport_TimeoutError', 'member_archive_window_unqualified', 'http_403', 'http_503')
        tasks = [({'id': name}, SEED, {'adapter': 'portal'}) for name in names]
        observation, window = 'member-fixture-' + uuid4().hex, (DAY, DAY)

        def observe_attempt(task, *_):
            reason = task[0]['id']
            return {'state': 'partial' if reason == 'http_503' else 'blocked', 'gaps': [{'reason': reason}]}

        with connect() as connection:
            run(connection, tasks, window, observation, self.directory, max_tasks=4, seconds=5,
                observer=observe_attempt)
            retry = transient_members(connection, tasks, window, observation)
            self.assertEqual(retry, {'transport_TimeoutError', 'http_503'})
            run(connection, tasks, window, observation, self.directory, max_tasks=4, seconds=5,
                observer=observe_attempt, retry_gaps=True, retry_roots=retry)
            self.assertEqual(transient_members(connection, tasks, window, observation), set())
