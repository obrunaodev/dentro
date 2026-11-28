"""Fence Bahia diary observations to exact authorities, dates and advertised PDFs."""

from datetime import date
import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless
from unittest.mock import patch

from rebuild.listings import ba_imap_protocol as imap, range_ba_imap as reader
from rebuild.listings.date_range import _daily_portal, observe
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.test_municipal_archive_referrals import pdf


SCOPE = 'municipal:executive:29:2900108'
OTHER = 'municipal:legislative:29:2900108'
ROOT = 'https://diario.abaira.ba.gov.br/'
PORTAL = 'https://www.abaira.ba.gov.br/'
DAY = date(2026, 11, 25)
ORIGINAL = imap.ORIGINALS + '2026_11_251444000011'
AUTHORITY = 'Prefeitura Municipal de Abaíra'
COVER = ['Prefeitura Municipal de Abaira', '25 de Novembro de 2026 - Ano XXII - No 1444', 'Edital de concurso']


class Publisher:
    def __init__(self, day=DAY):
        self.calls = []
        self.info = {'cod_cliente': 1, 'des_nome_org': AUTHORITY, 'des_cidade': 'Abaíra', 'des_uf': 'ba',
                     'des_url_sit': ROOT}
        stamp, file = day.isoformat(), f'{day:%Y_%m_%d}1444000011'
        self.listing = {'count': 1, 'pages': 1, 'page': 1, 'data': [{'key': stamp + 'T00:00:00', 'elements': [
            {'cod_documento': 1444, 'dat_envio': stamp + 'T09:15:07', 'des_arquivoa4': file,
             'bit_summary_ai': True},
        ]}]}
        self.cover = [COVER[0], f'{day:%d/%m/%Y} No 1444', COVER[2]]
        self.original = imap.ORIGINALS + file
        self.extra = {}

    def network(self, url, method, body, headers, limit, deadline, **options):
        self.calls.append((url, method, body, headers))
        if url == imap.INFO or url == imap.ARCHIVE:
            data = self.info if url == imap.INFO else self.listing
            return Response(url, json.dumps(data).encode(), 200,
                            {'access-control-allow-origin': headers['origin'], 'content-type': 'application/json'})
        if url == self.original:
            return Response(url, pdf(self.cover), 200, {'content-type': 'application/pdf'})
        if url in self.extra:
            status, raw = self.extra[url]
            return Response(url, raw, status, {'content-type': 'application/pdf'})
        return Response(url, reader._APP + b'<app-root></app-root>', 200, {'content-type': 'text/html'})


class BahiaIMAPTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.publisher = Publisher()
        self.profile = reader.profile_for(SCOPE, ROOT, 1)

    def fetch(self, root=ROOT, profile=None, cache=None):
        selected = self.profile if profile is None else profile
        return OfficialFetch(root, selected, self.path, monotonic() + 15, network=self.publisher.network, cache=cache)

    def observation(self):
        root = {'id': 'ba-imap-fixture', 'scope': SCOPE, 'kind': 'publication_directory', 'branch': 'executive'}
        return observe((root, ROOT, self.profile, DAY), (DAY, DAY), self.path, {}, monotonic() + 15,
                       fetch_class=lambda *args, **kwargs: self.fetch())

    def test_complete_day_uses_normal_checkpoint_reader_and_retains_archive_response(self):
        self.assertTrue(_daily_portal(self.profile))
        result = self.observation()
        self.assertEqual(result['state'], 'checked')
        self.assertEqual(len(result['editions']), 1)
        self.assertEqual(result['publications'][0]['page'], 1)
        archive, = [item for item in result['requests'] if item['method'] == 'POST']
        self.assertEqual(archive['parent'], imap.INFO)
        self.assertTrue((self.path / archive['sha256']).is_file())
        self.assertEqual(result['editions'][0]['edition_url'], ORIGINAL)

    def test_wrong_city_branch_day_and_edition_stay_unverified(self):
        for heading in ('Prefeitura Municipal de Abaira do Sul', 'Camara Municipal de Abaira'):
            with self.subTest(heading=heading):
                self.publisher.cover = [heading, *COVER[1:]]
                result = reader.scan(ROOT, DAY, self.fetch(), self.profile, monotonic() + 15)
                self.assertEqual(result['editions'], [])
                self.assertEqual(result['gaps'][0]['reason'], 'imap_original_masthead_issuer_mismatch')
        for heading in ('24 de novembro de 2026 Ano XXII No 1444', '25 de novembro de 2026 Ano XXII No 1445'):
            with self.subTest(heading=heading):
                self.publisher.cover = [COVER[0], heading, *COVER[2:]]
                result = reader.scan(ROOT, DAY, self.fetch(), self.profile, monotonic() + 15)
                self.assertEqual(result['gaps'][0]['reason'], 'imap_original_masthead_date_or_edition_mismatch')

    def test_competing_masthead_and_later_matching_date_stay_unverified(self):
        self.publisher.cover = ['Camara Municipal de Abaira', *COVER]
        result = self.observation()
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['gaps'][0]['reason'], 'imap_original_masthead_issuer_mismatch')
        self.publisher.cover = [COVER[0], '24 de novembro de 2026 Ano XXII No 1444', *COVER[1:]]
        result = self.observation()
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['gaps'][0]['reason'], 'imap_original_masthead_date_or_edition_mismatch')

    def test_extra_edition_failure_prevents_a_complete_checkpoint(self):
        group, = self.publisher.listing['data']
        file = '2026_11_251445000011'
        group['elements'].append({**group['elements'][0], 'cod_documento': 1445, 'des_arquivoa4': file})
        self.publisher.listing['count'] = 2
        url = imap.ORIGINALS + file
        for response, reason in (
                ((404, b''), 'http_404'),
                ((200, pdf(['Camara Municipal de Abaira', '25/11/2026 No 1445'])), 'imap_original_masthead_issuer_mismatch'),
                ((200, pdf([COVER[0], '24/11/2026 No 1445'])), 'imap_original_masthead_date_or_edition_mismatch')):
            with self.subTest(reason=reason):
                self.publisher.extra[url] = response
                result = self.observation()
                self.assertEqual(result['state'], 'partial')
                self.assertEqual([row['number'] for row in result['editions']], [1444])
                self.assertEqual(result['gaps'][0]['reason'], reason)
        self.publisher.extra[url] = (200, pdf([COVER[0], '25/11/2026 No 1445']))
        result = self.observation()
        self.assertEqual(result['state'], 'checked')
        self.assertEqual([row['number'] for row in result['editions']], [1444, 1445])
        group['elements'].pop()
        result = self.observation()
        self.assertEqual(result['state'], 'blocked')
        self.assertEqual(result['gaps'][0]['reason'], 'imap_edition_listing_date_or_count_mismatch')

    def test_wrong_tenant_does_not_request_its_archive(self):
        self.publisher.info['des_nome_org'] = 'Câmara Municipal de Abaíra'
        with self.assertRaisesRegex(ValueError, 'issuer_mismatch'):
            reader.read_tenant(ROOT, self.fetch(), self.profile)
        self.assertEqual({call[0] for call in self.publisher.calls}, {ROOT, imap.INFO})

    def test_no_editions_and_incomplete_archive_are_distinct(self):
        self.publisher.listing = {'data': [], 'page': 1, 'pages': 1, 'count': 0}
        result = reader.scan(ROOT, DAY, self.fetch(), self.profile, monotonic() + 15)
        self.assertEqual(result['editions'], [])
        self.assertEqual(result['gaps'], [])
        self.assertEqual(result['archive_coverage'][0]['listed_editions'], 0)
        self.publisher.listing['pages'] = 2
        with self.assertRaisesRegex(ValueError, 'listing_incomplete'):
            reader.scan(ROOT, DAY, self.fetch(), self.profile, monotonic() + 15)

    def test_transport_rejects_other_origins_dates_and_api_paths(self):
        fetch = self.fetch()
        fetch(ROOT)
        with self.assertRaisesRegex(SourceFailure, 'unverified_imap_request'):
            fetch(imap.INFO, parent=ROOT, headers={'origin': 'https://another.ba.gov.br'})
        origin, _ = imap.tenant(ROOT)
        fetch(imap.INFO, parent=ROOT, headers={'origin': origin})
        body = imap.request_body(1, DAY).replace(b'"2026-11-25"', b'"2026-11-01"', 1)
        with self.assertRaisesRegex(SourceFailure, 'unverified_imap_request'):
            fetch(imap.ARCHIVE, parent=imap.INFO, method='POST', body=body,
                  headers={'origin': origin, 'content-type': 'application/json'})
        with self.assertRaisesRegex(SourceFailure, 'unverified_imap_request'):
            fetch(imap.API + 'private', parent=imap.INFO)

    def test_shared_info_cache_never_reuses_another_municipality(self):
        cache = {}
        reader.read_tenant(ROOT, self.fetch(cache=cache), self.profile)
        root = 'https://diario.abare.ba.gov.br/homepage'
        other = reader.profile_for('municipal:executive:29:2900207', root)
        self.publisher.info.update(cod_cliente=3, des_nome_org='Prefeitura Municipal de Abaré',
                                   des_cidade='Abaré', des_url_sit=root.removesuffix('/homepage'))
        reader.read_tenant(root, self.fetch(root, other, cache), other)
        self.assertEqual([call[3]['origin'] for call in self.publisher.calls if call[0] == imap.INFO],
                         ['https://diario.abaira.ba.gov.br', 'https://diario.abare.ba.gov.br'])

    @skipUnless(os.environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_discovery_worker_uses_verified_referral_for_missing_diary(self):
        import psycopg
        from rebuild.listings.source_discovery_worker import run_one
        from rebuild.listings.source_url_registry import current, reuse_and_queue

        directory = 'https://www.directory.gov.br/'
        inventory, roots = self.path / 'inventory.json.gz', self.path / 'roots.json'
        inventory.write_bytes(gzip.compress(json.dumps({
            'schema_version': 1, 'authority': 'seed_inventory',
            'provenance': {'directory': {'url': directory, 'sha256': 'a' * 64}},
            'municipalities': [{'ibge_id': '2900108', 'uf': 'BA', 'name': 'Abaíra', 'municipal_status': 'unresolved',
                                'institution_leads': {'executive': [{'url': PORTAL, 'directory': 'directory',
                                                                      'authority': AUTHORITY}]}}],
        }).encode()))
        roots.write_text(json.dumps({'version': 1, 'roots': [
            {'url': directory, 'scopes': ['state:executive:29:-'], 'organization_scopes': []},
        ]}))

        def public_portal(url, deadline):
            if url == PORTAL:
                raw = f'<h1>{AUTHORITY}</h1><a href="{ROOT}">Diário Oficial</a>'.encode()
                return Response(url, raw, 200, {'content-type': 'text/html'})
            if url != ROOT:
                raise ValueError('unexpected_test_portal_url')
            return self.publisher.network(url, 'GET', None, {}, 4096, deadline)

        with (psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection,
              connection.transaction(force_rollback=True)):
            day, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
            self.publisher = Publisher(day)
            reuse_and_queue(connection, SCOPE, day)
            with patch('rebuild.listings.range_http._one_request', self.publisher.network):
                result = run_one(connection, self.path, registry=roots, fetcher=public_portal, inventory=inventory)
            self.assertEqual((result['state'], result['scope'], result['routes']), ('checked', SCOPE, 2))
            proof, = [evidence for kind, _, evidence in current(connection, SCOPE) if kind == 'diario']
            self.assertEqual((proof['verification'], proof['original_url']), (reader.QUALIFICATION, self.publisher.original))
            self.assertEqual(current(connection, OTHER), [])

    @skipUnless(os.environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_exact_scoped_enrollment_and_idempotent_original_registration(self):
        import psycopg
        from rebuild.listings.daily_store import set_enabled
        from rebuild.listings.publisher_schedule_batch import enroll_batch
        from tools.seed_ba_imap_publishers import record

        checksum = '1' * 64
        issuer = {'root': PORTAL, 'root_sha256': checksum, 'scope': SCOPE, 'authority': AUTHORITY}
        proof = {'root': ROOT, 'scope': SCOPE, 'authority': AUTHORITY, 'client': 1,
                 'issuer_portal': PORTAL, 'edition_day': DAY.isoformat(), 'verification': reader.QUALIFICATION,
                 'original_url': ORIGINAL}
        proof.update(dict.fromkeys(('issuer_portal_sha256', 'root_sha256', 'tenant_sha256', 'listing_sha256',
                                    'original_sha256'), checksum))
        row = {'scope': SCOPE, 'issuer': issuer, 'proof': proof}
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection:
            with self.assertRaisesRegex(ValueError, 'scope or referral mismatch'):
                record(connection, dict(row, scope=OTHER), DAY)
            self.assertTrue(record(connection, row, DAY))
            self.assertFalse(record(connection, row, DAY))
            enrolled, = enroll_batch(connection, 'ba-imap', DAY, 4, 1)
            self.assertEqual((enrolled['scope'], enrolled['url']), (SCOPE, ROOT))
            self.assertEqual(enroll_batch(connection, 'ba-imap', DAY, 4, 1), [])
            set_enabled(connection, enrolled['schedule_key'], False)
