"""Exercise official roster enrollment and member-scoped discovery at the I/O boundary."""
from datetime import date
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.core.encoding import digest
from rebuild.listings.date_range import run
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_member_archive import scan_member
from rebuild.listings.range_members import _retained_roster, transient_members
from rebuild.institutions.sync import connect


SEED = 'https://www.example.gov.br/orgao'
ARCHIVE = SEED + '/concursos'
DAY = date(2026, 11, 4)
RULE = {'official_suffixes': ['gov.br'], 'shared_hosts': ['www.example.gov.br']}
PROFILE = {'hosts': ['www.example.gov.br'], 'member_source': {'member_url': SEED}, 'member_discovery': RULE}
INDEX_RULE = {'container': 'ul.inventory', 'rows': 'li', 'title': 'a[href]', 'date': 'time[itemprop]',
              'link': 'a[href]', 'date_style': 'machine', 'publication_scope': 'https://docs.example.gov.br/notices'}


def _index_rows(*stamps):
    rows = ''.join(f'<li><a href="{INDEX_RULE["publication_scope"]}/{i}.pdf">Publicação {i}</a>'
                   f'<time itemprop="datePublished" datetime="{stamp}"></time></li>'
                   for i, stamp in enumerate(stamps))
    return f'<h1>Concursos Públicos</h1><ul class="inventory">{rows}</ul>'.encode()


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

    def test_directory_navigation_reaches_recruitment_but_not_sibling_or_procurement(self):
        directory = SEED + '/transparencia'
        recruitment = SEED + '/selecao'
        self.responses = {
            SEED: b'<a href="/outro/concursos">Concursos</a><a href="/orgao/transparencia">Transpar\xc3\xaancia</a>',
            directory: b'<a href="/orgao/fornecedores/processos-seletivos">Processos Seletivos</a>'
                       b'<a href="/orgao/selecao">Processos Seletivos</a>',
            recruitment: b'<h1>Processos Seletivos</h1>',
        }
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertEqual(self.calls, [SEED, directory, recruitment])
        self.assertEqual(found['archive_coverage'][0]['archive_urls'], [recruitment])

    def test_numbered_and_combined_collection_labels_preserve_member_scope(self):
        menu = SEED + '/pessoal'
        archive = menu + '/editais'
        self.responses = {
            SEED: '<a href="/orgao/pessoal">8. Servidores (ou empregados públicos)</a>'.encode(),
            menu: f'<a href="{archive}">8.3 Concursos e Processos Seletivos</a>'
                  '<a href="/outro/editais">8.3 Concursos e Processos Seletivos</a>'.encode(),
            archive: '<h1>8.3 Concursos e Processos Seletivos</h1>'.encode(),
        }
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertEqual(self.calls, [SEED, menu, archive])
        self.assertEqual(found['archive_coverage'][0]['archive_urls'], [archive])
        self.assertEqual(found['gaps'][-1]['reason'], 'member_archive_window_unqualified')

    def test_downloads_stay_out_of_html_walk_but_keep_explicit_dated_leads(self):
        download = ARCHIVE + '/formulario.docx'
        extensionless = ARCHIVE + '/ata'
        recruitment = ARCHIVE + '/selecao'
        self.responses = {
            SEED: f'<a href="{ARCHIVE}">Concursos</a>'.encode(),
            ARCHIVE: f'<h1>Concursos</h1><div class="paragraph"><a href="{download}">Concurso atual</a>'
                     f'<time itemprop="datePublished" datetime="{DAY}"></time></div>'
                     f'<a href="{extensionless}">Concursos</a><a href="{recruitment}">Concursos</a>'.encode(),
            extensionless: b'PK\x03\x04\x90\x80',
            recruitment: b'<h1>Processo Seletivo</h1>',
        }
        result = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertEqual(self.calls, [SEED, ARCHIVE, extensionless, recruitment])
        self.assertEqual([item['url'] for item in result['publications']], [download])
        self.assertEqual(result['archive_coverage'][0]['archive_urls'], [ARCHIVE, recruitment])
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['member_archive_window_unqualified'])

    def test_cms_page_link_and_portal_heading_discover_archive_without_proving_dates(self):
        home = 'https://instituicao.example.gov.br/'
        archive = home + '?page_id=483'
        profile = {**PROFILE, 'hosts': ['instituicao.example.gov.br']}
        self.responses = {
            home: ('<a href="?page_id=483">Concursos e Seleções</a>'
                   '<a href="?page_id=484">Concurso de Artigos Científicos</a>'
                   '<a href="?page_id=485&amp;redirect=1">Concursos</a>'
                   '<a href="https://other.gov.br/?page_id=486">Concursos</a>').encode(),
            archive: ('<html><head><title>Concursos e Seleções – Instituição</title></head>'
                      '<body><h1>Instituição</h1></body></html>').encode(),
        }
        result = scan_member(home, (DAY, DAY), self._fetch(home, profile), profile)
        self.assertEqual(self.calls, [home, archive])
        self.assertEqual(result['archive_coverage'][0]['archive_urls'], [archive])
        self.assertEqual(result['gaps'][-1]['reason'], 'member_archive_window_unqualified')

    def test_query_only_lookup_cannot_claim_a_shared_portal_member(self):
        self.responses = {SEED: b'<a href="?page_id=483">Concursos</a>'}
        result = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertEqual(self.calls, [SEED])
        self.assertEqual(result['archive_coverage'][0]['archive_urls'], [])

    def test_title_can_identify_a_collection_but_inline_svg_title_cannot(self):
        certificate = SEED + '/certidao-aprovacao-concurso'
        title = '<head><title>Instituição | Portal Concursos e Seleções</title></head>'
        self.responses = {
            SEED: (f'<a href="{ARCHIVE}">Concursos</a><a href="{certificate}">Certidão de concurso</a>'
                   '<svg><title>Concursos</title></svg>').encode(),
            ARCHIVE: (title + '<body><div>Portal Concursos e Seleções</div></body>').encode(),
            certificate: (title + '<body><h1>Certidão de aprovação em concurso</h1></body>').encode(),
        }
        result = scan_member(SEED, (DAY, DAY), self._fetch(SEED, PROFILE), PROFILE)
        self.assertIn(certificate, self.calls)
        self.assertEqual(result['archive_coverage'][0]['archive_urls'], [ARCHIVE])

    def test_reviewed_index_qualifies_only_its_own_window_and_keeps_secondary_gap(self):
        profile = {**PROFILE, 'member_discovery': {**RULE, 'publication_indexes': {ARCHIVE: INDEX_RULE}}}
        self.responses = {SEED: f'<a href="{ARCHIVE}">Publicações</a>'.encode()}
        for stamps, state, reason, count in (
                (('2026-11-05', '2026-11-04', '2026-11-03'), 'qualified', None, 1),
                (('2026-11-05', '2026-11-03'), 'qualified', None, 0),
                (('2026-11-05', '2026-11-04'), 'unqualified', 'member_publication_window_unbounded', 1),
                (('2026-11-05', '2026-11-03', '2026-11-04'), 'unqualified',
                 'member_publication_order_or_identity_unverified', 1),
                (('2026-11-05', 'invalid', '2026-11-03'), 'unqualified', 'member_publication_date_unqualified', 0)):
            with self.subTest(stamps=stamps):
                self.responses[ARCHIVE] = _index_rows(*stamps)
                found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
                index, = found['archive_coverage'][0]['publication_indexes']
                self.assertEqual(index['state'], state)
                self.assertEqual(index.get('reason'), reason)
                self.assertEqual(len(found['publications']), count)
                if state == 'qualified':
                    self.assertEqual(found['gaps'][-1]['reason'], 'member_other_publication_channels_unverified')

    def test_exact_homepage_query_stays_bound_to_the_directory_field(self):
        home = 'https://orgao.example.gov.br/portal?view=public'
        rule = {**RULE, 'homepage': {'container': 'div.site-oficial', 'query_urls': [home]}}
        profile = {**PROFILE, 'member_discovery': rule}
        self.responses = {
            SEED: f'<div class="site-oficial"><a href="{home}">Site</a>'
                  f'<a href="{home}&mode=other">Other</a></div>'.encode(),
            home: b'<p>Portal</p>',
        }
        found = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
        self.assertEqual(self.calls, [SEED, home])
        self.assertEqual(found['archive_coverage'][0]['scope'], home.split('?')[0])

    def test_reviewed_homepage_migration_does_not_enroll_other_members(self):
        seed = 'https://legacy.example.gov.br/'
        home = 'https://court.example.tc.br/'
        rule = {'official_suffixes': ['gov.br', 'tc.br'],
                'home_redirect_hosts': {'legacy.example.gov.br': 'court.example.tc.br'}}
        profile = {**PROFILE, 'hosts': ['legacy.example.gov.br'], 'member_discovery': rule}
        location = home

        def network(url, method, body, headers, limit, deadline):
            if url == seed:
                return Response(url, b'', 301, {'location': location})
            self.assertEqual(url, home)
            return Response(url, b'<h1>Concursos</h1>', 200, {})

        fetch = OfficialFetch(seed, profile, self.directory, time.monotonic() + 10, network=network)
        result = scan_member(seed, (DAY, DAY), fetch, profile)
        self.assertEqual(result['archive_coverage'][0]['scope'], home)
        location = 'https://another.example.tc.br/'
        fetch = OfficialFetch(seed, profile, self.directory, time.monotonic() + 10, network=network)
        result = scan_member(seed, (DAY, DAY), fetch, profile)
        self.assertEqual(result['gaps'][0]['reason'], 'unverified_source_edge')

    def test_linked_department_filter_can_verify_empty_without_claiming_member_absence(self):
        catalog = 'https://www.example.gov.br/jobs/orgao'
        query = catalog + '?start=2026-11-04&end=2026-11-04'
        rule = {'url': catalog, 'view': 'div.scope', 'view_class': 'jobs',
                'fields': ['start', 'end'], 'publication_scope': ARCHIVE}
        profile = {**PROFILE, 'member_discovery': {**RULE, 'date_filter_indexes': {SEED: rule}}}
        form = ('<div class="scope jobs"><form class="views-exposed-form" action="/jobs/orgao" method="get">'
                '<input type="date" name="start" value="{start}">'
                '<input type="date" name="end" value="{end}"></form>')
        inventory = (f'<div class="view-content"><a href="{ARCHIVE}/1">Opening</a></div>'
                     '<div class="view-footer">Nº de Publicações: 1</div></div>')
        empty = '<div class="view-empty">Não há resultado para a pesquisa.</div></div>'
        self.responses = {SEED: f'<a href="{catalog}">Jobs</a>'.encode(), catalog: (form.format(start='', end='') + inventory).encode(),
                          query: (form.format(start=DAY.isoformat(), end=DAY.isoformat()) + empty).encode()}
        result = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
        proof = result['archive_coverage'][0]['filtered_publication_index']
        self.assertEqual(self.calls, [SEED, catalog, query])
        self.assertEqual((proof['rows'], proof['query_rows']), (1, 0))
        self.assertEqual(result['gaps'][-1]['reason'], 'member_other_publication_channels_unverified')
        self.responses[query] = self.responses[query].replace(b'2026-11-04', b'2026-11-05')
        result = scan_member(SEED, (DAY, DAY), self._fetch(SEED, profile), profile)
        self.assertNotIn('filtered_publication_index', result['archive_coverage'][0])
        self.assertEqual(result['gaps'][0]['reason'], 'member_publication_date_filter_unacknowledged')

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
