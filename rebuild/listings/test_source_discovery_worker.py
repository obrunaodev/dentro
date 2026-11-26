"""Verify evidence-backed shared publisher enrollment and replay in PostgreSQL."""
from datetime import date
import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import psycopg

from rebuild.institutions.source import digest
from rebuild.listings.range_http import Response
from rebuild.listings.source_discovery_worker import _read_root, _verified_portal, run_one
from rebuild.listings.source_portal_html import decode
from rebuild.listings.source_url_registry import _record, current, reuse_and_queue


class PublisherReachabilityTests(TestCase):
    def test_official_referral_to_inaccessible_publisher_is_held(self):
        scope = 'municipal:executive:31:3106200'
        root, publisher = 'https://prefeitura.example.gov.br/', 'https://diario.example.gov.br/'
        html = f'<h1>Prefeitura Exemplo</h1><a href="{publisher}">Diário Oficial</a>'.encode()
        rule = {'url': root, 'scopes': [scope], 'organization_scopes': [scope],
                'authority_marker': 'Prefeitura Exemplo', 'publisher_caption': 'Diário Oficial'}

        def fetch(url, deadline):
            return Response(url, html, 200, {'content-type': 'text/html'}) if url == root else Response(
                url, b'Forbidden', 403, {'content-type': 'text/html'})

        with TemporaryDirectory() as folder:
            routes, issue = _read_root(rule, Path(folder), 100, fetch)
        self.assertEqual([row[0] for row in routes], ['orgao'])
        self.assertEqual(issue, 'publisher_endpoint_unqualified')


class PortalCharsetTests(TestCase):
    def test_official_state_domain_and_directory_alias_bind_the_same_ibge_authority(self):
        candidate = {'url': 'https://portal.ac.gov.br/', 'scope': 'municipal:executive:12:1200807',
                     'authority': 'Prefeitura Municipal de Porto Acre', 'directory_sha256': 'a' * 64,
                     'directory_url': 'https://directory.gov.br/municipios'}
        cases = [(candidate['url'], 'Prefeitura de Porto Acre - AC', True),
                 (candidate['url'], 'Prefeitura de Porto Acre do Sul', False),
                 (candidate['url'], 'Câmara Municipal de Porto Acre', False),
                 (candidate['url'], 'Prefeitura de Porto Acre - AM', False),
                 ('https://portal.am.gov.br/', 'Prefeitura de Porto Acre - AC', False),
                 ('https://portal.ac.gov.br/noticias/edital', 'Prefeitura de Porto Acre - AC', False),
                 ('https://ac.gov.br.example.org/', 'Prefeitura de Porto Acre - AC', False)]
        with TemporaryDirectory() as folder:
            for url, title, should_bind in cases:
                raw = f'<html><title>{title}</title></html>'.encode()
                def fetch(address, deadline):
                    return Response(address, raw, 200, {'content-type': 'text/html'})
                with self.subTest(url=url, title=title):
                    if should_bind:
                        proof = _verified_portal({**candidate,'url':url}, Path(folder), 100, fetch)
                        self.assertEqual(proof['issuer_masthead'], title)
                    else:
                        with self.assertRaisesRegex(ValueError, 'authority_unverified'):
                            _verified_portal({**candidate,'url':url}, Path(folder), 100, fetch)

    def test_scoped_portal_verifies_declared_encoding_and_keeps_original_bytes(self):
        url = 'https://camara.example.gov.br/'
        candidate = {'url': url, 'authority': 'Câmara Municipal de Exemplo'}
        title = '<title>Câmara Municipal de Exemplo</title>'
        legacy = '<meta content="text/html; charset=iso-8859-1" http-equiv="Content-Type">'
        for meta, header in (('', 'text/html; charset=ISO-8859-1'), (legacy, 'text/html')):
            raw = ('<html><head>' + meta + title + '</head></html>').encode('iso-8859-1')

            def fetch(address, deadline):
                return Response(address, raw, 200, {'content-type': header})

            with self.subTest(meta=meta), TemporaryDirectory() as folder:
                proof = _verified_portal(candidate, Path(folder), 100, fetch)
                self.assertEqual(proof['root_charset'], 'iso-8859-1')
                self.assertEqual(proof['root_content_type'], header)
                self.assertEqual((Path(folder) / proof['root_sha256']).read_bytes(), raw)

    def test_compatible_conflicts_require_html_and_preserve_literal_text(self):
        utf8 = 'text/html; charset=UTF-8'
        legacy = '<meta charset="windows-1252">'
        self.assertEqual(decode((legacy+'<title>Itajá – Área</title>').encode(), utf8)[1], 'utf-8')
        self.assertEqual(decode((legacy+'<title>Local</title>').encode(), utf8)[1], 'utf-8')
        dash = legacy+'<title>Câmara – atos</title>'
        self.assertEqual(decode(dash.encode('windows-1252'),'text/html; charset=ISO-8859-1'), (dash,'windows-1252'))
        from codecs import BOM_UTF8
        clear = '<meta charset="iso-8859-1"><title>Órgão</title>'
        self.assertEqual(decode(BOM_UTF8+clear.encode(),'text/html; charset=iso-8859-1'),(clear,'utf-8'))
        for raw, header in (((legacy+'<title>Câmara</title>').encode(), utf8),
                            ((legacy+'<title>\u0081</title>').encode(), utf8),
                            ((legacy+'<title>Itajá – Área</title>').encode(), 'application/json; charset=UTF-8')):
            with self.subTest(header=header), self.assertRaisesRegex(ValueError, 'Conflicting'):
                decode(raw, header)

    def test_charset_conflicts_and_undeclared_legacy_bytes_are_held(self):
        mixed = b'<head><meta charset="UTF-8"><title>C\xe2mara</title></head>'
        legacy = b'<head><title>C\xe2mara</title></head>'
        for raw, media in ((mixed, 'text/html; charset=ISO-8859-1'),
                           (legacy, 'text/html; charset=ISO-8859-1; charset=UTF-8'),
                           (legacy, 'text/html; charset=UTF-16'), (legacy, 'text/html')):
            with self.subTest(media=media), self.assertRaises(ValueError):
                decode(raw, media)
        window = '<head><meta charset=windows-1252>– Câmara</head>'
        self.assertEqual(decode(window.encode('windows-1252'), 'text/html; charset=CP1252'), (window, 'windows-1252'))
        utf8 = '<head><!-- <meta charset=iso-8859-1> -->Câmara</head>'
        self.assertEqual(decode(utf8.encode(), 'text/html'), (utf8, 'utf-8'))


@skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated migrated database required')
class SourceDiscoveryTests(TestCase):
    def test_inventory_portal_is_recorded_for_the_exact_scope(self):
        scope = 'municipal:executive:31:3106200'
        fallback = 'https://prefeitura.example.gov.br/'
        directory = 'https://directory.example.gov.br/'
        with (TemporaryDirectory() as temporary,
              psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection,
              connection.transaction(force_rollback=True)):
            work = Path(temporary)
            registry = work / 'roots.json'
            registry.write_text(json.dumps({'version': 1, 'roots': [{
                'url': directory, 'scopes': ['state:executive:31:-'], 'organization_scopes': [],
            }]}))
            inventory = work / 'map.json.gz'
            inventory.write_bytes(gzip.compress(json.dumps({
                'schema_version': 1, 'authority': 'seed_inventory',
                'provenance': {'directory': {'url': directory, 'sha256': 'a' * 64}},
                'municipalities': [{'ibge_id': '3106200', 'name': 'Exemplo', 'municipal_status': 'unresolved',
                                    'institution_leads': {'executive': [{'url': fallback, 'directory': 'directory'}]}}],
            }).encode()))

            def fetch(url, deadline):
                self.assertEqual(url, fallback)
                html = b'<div id="first" id="second"><h1>Prefeitura de Exemplo</h1></div>'
                return Response(url, html, 200, {'content-type': 'text/html'})

            reuse_and_queue(connection, scope, date(2026, 11, 22))
            result = run_one(connection, work, registry=registry, fetcher=fetch, inventory=inventory)
            self.assertEqual(result['routes'], 1)
            self.assertEqual([(kind, url) for kind, url, _ in current(connection, scope)], [('orgao', fallback)])
            self.assertEqual(current(connection, 'municipal:legislative:31:3106200'), [])

    def test_verified_shared_publisher_replay_and_ambiguous_link(self):
        scopes = ['municipal:executive:31:3106200','municipal:legislative:31:3106200']
        root, publisher = 'https://camara.example.gov.br/', 'https://diario.example.gov.br/'
        html = ('<h1>Câmara Exemplo</h1><a href="'+publisher+'">Diário Oficial</a>').encode()
        rule = {'url':root, 'scopes':scopes, 'organization_scopes':scopes[1:],
                'authority_marker':'Câmara Exemplo','publisher_caption':'Diário Oficial'}
        with (TemporaryDirectory() as temporary,
              psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'],autocommit=True) as connection,
              connection.transaction(force_rollback=True)):
            work = Path(temporary)
            registry = work/'diretorios.json'
            registry.write_text(json.dumps({'version':1,'roots':[rule]}))
            inventory = work/'inventory.json.gz'
            inventory.write_bytes(gzip.compress(json.dumps({
                'schema_version': 1, 'authority': 'seed_inventory', 'municipalities': [], 'provenance': {},
            }).encode()))
            pages = {root: html,publisher:'<h1>Diário Oficial</h1>'.encode()}
            calls = []

            def fetch(url, deadline):
                calls.append(url)
                return Response(url,pages[url],200,{'content-type':'text/html'})

            for scope in scopes:
                reuse_and_queue(connection,scope,date(2026,11,22))
            self.assertEqual(run_one(connection,work,registry=registry,fetcher=fetch,inventory=inventory)['routes'],2)
            self.assertEqual(calls,[root,publisher])
            self.assertTrue((work/'source-discovery-bodies'/digest(html)).is_file())
            for scope in scopes:
                self.assertIn(('diario',publisher),[(kind,url) for kind,url,_ in current(connection,scope)])
            connection.execute('UPDATE dentro_iaia_source_discovery_attempt SET next_attempt=clock_timestamp()')
            run_one(connection,work,registry=registry,fetcher=fetch,inventory=inventory)
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_iaia_official_publisher'
                ' WHERE url=%s',(publisher,)).fetchone(),(1,))
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_iaia_official_source_history'
                ' WHERE url=%s',(publisher,)).fetchone(),(2,))
            _record(connection,scopes,'diario','another-official-citation',
                    date(2026,11,22),publisher,{'independent_fixture_citation':True})
            for scope in scopes:
                self.assertEqual(sum((kind,url)==('diario',publisher)
                                     for kind,url,_ in current(connection,scope)),1)
            pages[root] += b'<a href="https://other.example.gov.br/">Diario Oficial</a>'
            calls.clear()
            connection.execute('UPDATE dentro_iaia_source_discovery_attempt SET next_attempt=clock_timestamp()')
            result = run_one(connection,work,registry=registry,fetcher=fetch,inventory=inventory)
            self.assertIn('publisher_link_missing_or_ambiguous',result['issues'])
            self.assertEqual(calls,[root])
