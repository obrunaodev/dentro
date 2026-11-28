"""Directory navigation, publication-date semantics and organizer isolation regressions."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from rebuild.blind.handoff import _organizer_card, _StaticHandoffHTML, discover
from rebuild.blind.handoff_capture import retained_fetcher
from rebuild.blind.handoff_directory_week import run_directories
from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates
from rebuild.blind.handoff_transport import scoped_fetcher, validate_hops
from rebuild.blind.handoff_trust import scope_for
from rebuild.blind.test_handoff import receipt

ROOT = 'https://university.edu.br/'
SCHOOL = 'https://school.university.edu.br/'
BANK = 'https://organizer.org.br/'
ACCOUNT = 'https://account.organizer.org.br/answers'
POLICY = {'version': 1, 'scopes': [
    {'id': 'institution', 'url': ROOT, 'kind': 'institution'},
    {'id': 'school', 'url': SCHOOL, 'kind': 'institution'},
    {'id': 'organizer', 'url': BANK, 'kind': 'organizer'},
    {'id': 'account', 'url': ACCOUNT, 'kind': 'restricted'}],
    'edges': [['institution', 'school'], ['school', 'organizer'], ['organizer', 'account']]}
WINDOW = ('2032-11-09', '2032-11-15')


def graph_run(pages, policy=POLICY):
    requested = []
    def boundary(url, allowed, deadline, *, max_bytes):
        requested.append(url)
        value = pages[url]
        if isinstance(value, dict):
            return value
        return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')
    notice = {'url': ROOT, 'sha256': receipt(ROOT, pages[ROOT])['sha256'], 'text': ROOT,
              'locator': {'source_kind': 'institution_directory'}}
    return discover(notice, policy, WINDOW, fetcher=boundary, directory=True)[0], requested


class DirectoryTests(unittest.TestCase):
    def test_directory_accepts_explicit_latin1_and_rejects_conflicting_meta(self):
        html = ('<meta charset="iso-8859-1"><h1>Concurso Público Edital Nº 42/2032</h1>'
                '<p><a href="aviso.pdf">Resultado definitivo</a> Publicação: 10/11/2032</p>')
        root = {**receipt(ROOT,html.encode('iso-8859-1'),'text/html'),
                'http_content_type':'text/html; charset=iso-8859-1'}
        notice = {'url':ROOT,'sha256':root['sha256'],'text':ROOT,'locator':{'source_kind':'institution_directory'}}

        def fetch(url, *_args, **_kwargs):
            return root if url == ROOT else receipt(url,b'%PDF-1.4\n%%EOF','application/pdf')

        report,_ = discover(notice,POLICY,WINDOW,fetcher=fetch,directory=True)
        self.assertEqual(report['acquired_documents'],1)
        root['http_content_type'] = 'text/html; charset=utf-8'
        report,_ = discover(notice,POLICY,WINDOW,fetcher=fetch,directory=True)
        self.assertEqual(report['acquired_documents'],0)

    def test_event_root_reads_dated_file_icon_without_borrowing_other_dates(self):
        pages = {
            ROOT: ('<h1>Concurso Público Edital Nº 42/2032</h1><table>'
                   '<tr><td>Resultado definitivo</td><td><a href="aviso.pdf"><img alt="PDF"></a></td>'
                   '<td>Publicação: 10/11/2032. Validade: 15/12/2032.</td></tr></table>'),
            ROOT+'aviso.pdf': b'%PDF-1.4\n%%EOF',
        }
        report, requested = graph_run(pages)
        self.assertIn(ROOT+'aviso.pdf',requested)
        document, = report['documents']
        self.assertEqual(document['publication_date'],'2032-11-10')
        self.assertIn('Resultado definitivo',document['listing_origins'][0]['listing_row'])
        self.assertEqual(document['download_status'],'acquired')

    def test_seed_timeout_retries_the_same_official_root(self):
        config = {'policy': POLICY, 'roots': [{
            'url': ROOT, 'lane': 'federal', 'provenance_url': ROOT,
            'provenance_sha256': '0' * 64, 'reason': 'Reviewed institution directory',
        }]}
        calls = []

        def boundary(url, allowed, deadline, *, max_bytes):
            calls.append((url, allowed, deadline))
            if len(calls) == 1:
                raise TimeoutError('Temporary directory timeout')
            return receipt(url, '<p>Official directory</p>')

        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'audit'
            result = run_directories(config, output, WINDOW, fetcher=boundary)
            gaps = json.loads((output / 'handoff.json').read_bytes())['input_gaps']
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(result['reports'], 1)
        self.assertEqual(gaps, [])

    def test_directory_deadline_is_shared_across_reviewed_roots(self):
        config = {'policy': POLICY, 'roots': [
            {'url': root, 'lane': 'federal', 'provenance_url': ROOT, 'provenance_sha256': '0' * 64,
             'reason': 'Reviewed directory fixture'} for root in (ROOT, SCHOOL)
        ]}
        clock, calls = [100], []

        def boundary(url, _allowed, deadline, *, max_bytes):
            self.assertEqual(deadline, 110)
            calls.append(url)
            clock[0] = 110
            return receipt(url, '<p>Official directory</p>')

        with tempfile.TemporaryDirectory() as scratch, patch('time.monotonic', side_effect=lambda: clock[0]):
            output = Path(scratch) / 'bounded'
            result = run_directories(config, output, WINDOW, fetcher=boundary, seconds=10)
            gaps = json.loads((output / 'handoff.json').read_bytes())['input_gaps']
        self.assertEqual(calls, [ROOT])
        self.assertEqual(result['status'], 'bounded')
        self.assertEqual([item['url'] for item in gaps], [ROOT, SCHOOL])

    def test_discovered_directory_timeout_retries_inside_the_original_budget(self):
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: '<a href="edital">Concurso Público Edital 42/2032</a>',
                 SCHOOL + 'edital': '<li>10/11/2032 <a href="aviso.pdf">Lista preliminar</a></li>',
                 SCHOOL + 'aviso.pdf': b'%PDF-1.4\n%%EOF'}
        notice = {'url': ROOT, 'sha256': receipt(ROOT, pages[ROOT])['sha256'], 'text': ROOT,
                  'locator': {'source_kind': 'institution_directory'}}
        for recover in (True, False):
            attempts = []

            def boundary(url, allowed, deadline, *, max_bytes):
                attempts.append(url)
                if url == SCHOOL and (attempts.count(url) == 1 or not recover):
                    raise TimeoutError('publisher read timed out')
                raw = pages[url]
                return receipt(url, raw, 'application/pdf' if isinstance(raw, bytes) else 'text/html')

            with self.subTest(recover=recover):
                report, _ = discover(notice, POLICY, WINDOW, fetcher=boundary, directory=True)
                self.assertEqual(attempts.count(SCHOOL), 2)
                self.assertEqual(report['requests'], len(attempts))
                self.assertEqual(bool(report['acquired_documents']), recover)
                failures = [gap for gap in report['gaps'] if gap['reason'] == 'publisher read timed out']
                self.assertEqual(len(failures), int(not recover))

    def test_opening_referral_survives_the_notice_window_without_admission(self):
        event = SCHOOL + 'event'
        opening = '<li>04/08/2032 <a href="original.pdf">Edital de Concurso Público do Instituto Nº 007/2032</a></li>'
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: '<a href="event">Concurso Público Edital 7/2032</a>',
                 event: opening + '<li>10/11/2032 <a href="aviso.pdf">Lista preliminar</a></li>',
                 SCHOOL + 'aviso.pdf': b'%PDF-1.4 retained'}
        report, requests = graph_run(pages)
        self.assertEqual(report['parent_opening_referrals'], [{
            'url': SCHOOL + 'original.pdf', 'published_on': '2032-08-04',
            'declared_identifier': '7/2032', 'kind': 'opening_referral',
            'listing_url': event, 'listing_sha256': receipt(event, pages[event])['sha256'],
        }])
        self.assertNotIn(SCHOOL + 'original.pdf', requests)
        self.assertEqual(report['acquired_documents'], 1)
        pages[event] += opening.replace('original.pdf', 'second.pdf')
        disputed, _ = graph_run(pages)
        self.assertNotIn('parent_opening_referrals', disputed)

    def _card(self, html):
        task = {'url': BANK, 'event': False}
        state = {'durable': True, 'policy': POLICY, 'terms': {'editions': {'7/2032'}, 'issuers': {'university'}}}
        return _organizer_card(_StaticHandoffHTML(html), task, state)

    def test_one_independently_named_static_card_supplies_the_event_target(self):
        heading = 'Concurso Público da University - Edital Nº 007/2032'
        other = '<article><h2>Concurso Público do Other - Edital 7/2032</h2><a href="other">Saiba Mais</a></article>'
        semantic = f'<article><h2>{heading}</h2><div><a href="event">Saiba Mais</a></div></article>'
        published = (f'<div><div><p>Publicado em:</p><p>29/07 <small>/32</small></p></div>'
                     f'<div><p>University</p><p><span>{heading}</span></p></div>'
                     '<div><a href="event">Saiba Mais</a></div></div>')
        for card in (semantic, published):
            self.assertEqual(self._card(other + card), ('event', heading))

    def test_static_event_card_cannot_borrow_a_title_or_suppress_ambiguity(self):
        heading = '<h2>Concurso Público da University - Edital 007/2032</h2>'
        cta = '<a href="event">Saiba Mais</a>'
        for html in (
            f'<div><article>{heading}</article><article>{cta}</article></div>',
            f'<div><div>{heading}</div><div>{cta}</div></div>',
            f'<div><div>Publicado em: 29/07/2032</div><div class="card">{heading}</div><div class="card">{cta}</div></div>',
            f'<article><div hidden>{heading}</div>{cta}</article>',
            f'<div hidden><article>{heading}{cta}</article></div>',
            f'<article><p>University</p><h2>Concurso Público - Edital 7/2032</h2>{cta}</article>',
            f'<article>{heading}<h2>Concurso Público do Other - Edital 7/2032</h2>{cta}</article>',
            f'<article>{heading}{heading}{cta}</article>',
            f'<article>{heading}{cta}{cta}</article>',
            f'<article>{heading}{cta}<a href="other">Ver Detalhes</a></article>',
            f'<article>{heading}{cta}</article><article>{heading}<a href="other">Saiba Mais</a></article>',
        ):
            with self.subTest(html=html):
                self.assertIsNone(self._card(html))

    def test_another_institution_and_prior_year_event_with_current_updates(self):
        pages = {ROOT: '<a href="units">Unidades de Ensino</a>',
                 ROOT + 'units': f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: '<a href="jobs">Concursos Públicos</a>',
                 SCHOOL + 'jobs': '<a href="old-event">Edital 42/2030</a>',
                 SCHOOL + 'old-event': '<li>10 de novembro de 2032 <a href="a.pdf">Lista</a></li>',
                 SCHOOL + 'a.pdf': b'%PDF-1.4 retained'}
        report, requested = graph_run(pages)
        self.assertEqual(report['acquired_documents'], 1)
        self.assertEqual(report['documents'][0]['publication_date'], '2032-11-10')
        self.assertEqual(requested, list(pages))

    def test_shared_organizer_rejects_competing_event_and_never_requests_account(self):
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: f'<p>Concurso Público university 2030 <a href="{BANK}university2030">Concurso university2030</a></p>'}
        # Institution identity is taken from the actual parent host, not the root's name.
        pages[SCHOOL] = pages[SCHOOL].replace('university2030', 'school2030')
        pages[BANK + 'school2030'] = (
            '<li>10/11/2032 <a href="own.pdf">Anexo Edital 42/2030</a></li>'
            '<li>10/11/2032 <a href="wrong">Concurso Público 43/2030</a></li>'
            f'<li>11/11/2032 <a href="{ACCOUNT}">Respostas aos recursos</a></li>'
            f'<li><a href="{ACCOUNT}?undated=1">Respostas aos recursos</a></li>')
        # Bind by an explicit institutional edital identity instead of an organizer-only token.
        pages[SCHOOL] = f'<a href="{BANK}school2030">Concurso Público Edital 42/2030</a>'
        pages[BANK + 'own.pdf'] = b'%PDF-1.4 correct'
        report, requested = graph_run(pages)
        self.assertNotIn(BANK + 'wrong', requested)
        self.assertTrue(all(not url.startswith(ACCOUNT) for url in requested))
        self.assertEqual(len(report['documents']), 2)
        restricted = next(row for row in report['documents'] if row['official_url'] == ACCOUNT)
        self.assertEqual(restricted['access_status'], 'restricted_listing_only')
        self.assertEqual(restricted['download_status'], 'discovered')
        self.assertNotIn('evidence_sha256', restricted)
        self.assertTrue(any('Restricted listing has no' in gap['reason'] for gap in report['gaps']))

    def test_semantic_publication_time_overrides_signature_and_modified_dates(self):
        html = ('<div itemscope itemtype="https://schema.org/CreativeWork">'
                '<a href="a"><span itemprop="name">Edital de 6 de novembro de 2032</span></a>'
                '<time itemprop="datePublished" datetime="2032-11-09T10:00:00">9 Novembro 2032</time>'
                '<time itemprop="dateModified" datetime="2032-11-12">12 Novembro 2032</time></div>'
                '<div itemscope itemtype="https://schema.org/CreativeWork">'
                '<a href="b"><span itemprop="name">Outra lista</span></a>'
                '<time itemprop="datePublished" datetime="2032-11-11">11 Novembro 2032</time></div>')
        rows = list(ListingHTML(html).rows())
        self.assertEqual([row['date'] for row in rows], ['2032-11-09', '2032-11-11'])
        self.assertTrue(all(row['date_origin'] == 'component_publication_time' for row in rows))
        self.assertEqual(dates('Publicado em 11 Novembro 2032'), {'2032-11-11'})
        with self.assertRaises(ValueError):
            dates('31 de fevereiro de 2032')

    def test_cms_date_rows_are_isolated_and_ambiguous_text_stays_ambiguous(self):
        html = ('<div class="paragraph"><time datetime="2032-11-10">10/11/2032</time>'
                '<div><p><a href="a">Edital de 6 de novembro de 2032</a></p></div></div>'
                '<div class="paragraph"><time datetime="2032-11-11">11/11/2032</time>'
                '<div><p><a href="b">Lista</a></p></div></div>'
                '<li>10/11/2032 e 11/11/2032 <a href="c">Ambíguo</a></li>')
        rows = list(ListingHTML(html).rows())
        self.assertEqual([row['date'] for row in rows], ['2032-11-10', '2032-11-11', None])
        self.assertTrue(rows[2]['ambiguous_date'])

    def test_modified_only_time_cannot_supply_a_publication_date(self):
        rows = list(ListingHTML(
            '<div class="paragraph"><time itemprop="dateModified" datetime="2032-11-10">10/11/2032</time>'
            '<p><a href="modified">Edital de 6 de novembro de 2032</a></p></div>'
            '<div class="paragraph"><time datetime="2032-11-11">11/11/2032</time>'
            '<p><a href="published">Lista publicada</a></p></div>').rows())
        self.assertIsNone(rows[0]['date'])
        self.assertIn('only non-publication time', rows[0]['date_error'])
        self.assertEqual(rows[1]['date'], '2032-11-11')

    def test_duplicate_attribute_values_allowed_but_conflicts_rejected(self):
        self.assertEqual(len(list(ListingHTML('<a href="a" target="_blank" target="_blank">A</a>').rows())), 1)
        with self.assertRaises(ValueError):
            ListingHTML('<a href="a" href="b">A</a>')

    def test_scoped_redirect_receipts_reject_escape_loop_and_hop_overflow(self):
        body = receipt(BANK + 'final', '<p>Official</p>')
        body.update(requested_url=BANK + 'old', hops=[{'url': BANK + 'old', 'status': 301},
                                                    {'url': BANK + 'final', 'status': 200}])
        validate_hops(body, BANK + 'old', POLICY)
        for target in [ROOT, 'https://evil.org.br/']:
            invalid = {**body, 'url': target, 'hops': [body['hops'][0], {'url': target, 'status': 200}]}
            with self.assertRaises(ValueError):
                validate_hops(invalid, BANK + 'old', POLICY)
        for hops in [[body['hops'][0], body['hops'][0]], body['hops'] * 3]:
            with self.assertRaises(ValueError):
                validate_hops({**body, 'hops': hops}, BANK + 'old', POLICY)


    def test_docman_provider_identity_preserves_aliases_and_separates_other_ids(self):
        def component(path, identity, protocol=True):
            cls = 'docman_document' if protocol else 'custom_document'
            return (f'<div class="{cls}" itemtype="https://schema.org/CreativeWork">'
                    f'<a href="{path}" data-id="{identity}"><span itemprop="name">Same title</span></a>'
                    '<time itemprop="datePublished" datetime="2032-11-10">10 Novembro 2032</time></div>')
        pages = {ROOT: '<a href="event">Edital 42/2030</a>' + f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 ROOT + 'event': component('alias-a', '100') + component('alias-b', '100')
                                 + component('other', '101') + component('unscoped', '100', False)
                                 ,
                 SCHOOL: '<a href="event">Edital 42/2030</a>',
                 SCHOOL + 'event': component('same-id', '100'),
                 ROOT + 'alias-a': '<a href="a.pdf">Download</a>',
                 ROOT + 'alias-b': '<a href="a.pdf">Download</a>',
                 ROOT + 'other': '<a href="b.pdf">Download</a>',
                 ROOT + 'unscoped': '<a href="c.pdf">Download</a>',
                 SCHOOL + 'same-id': '<a href="d.pdf">Download</a>',
                 ROOT + 'a.pdf': b'%PDF-1.4 a', ROOT + 'b.pdf': b'%PDF-1.4 b',
                 ROOT + 'c.pdf': b'%PDF-1.4 c', SCHOOL + 'd.pdf': b'%PDF-1.4 d'}
        report, requested = graph_run(pages)
        self.assertEqual(len(report['documents']), 4)
        self.assertEqual(report['acquired_documents'], 4)
        alias = next(document for document in report['documents']
                     if document['official_url'] == ROOT + 'alias-a')
        self.assertEqual(alias['provider_id'], {'protocol': 'docman', 'id': '100'})
        self.assertTrue({ROOT + 'alias-a', ROOT + 'alias-b'} <=
                        {origin['official_url'] for origin in alias['listing_origins']})
        self.assertEqual(requested.count(ROOT + 'a.pdf'), 1)

    def test_docman_ids_are_namespaced_by_qualified_same_host_source_paths(self):
        school_a, school_b = ROOT + 'school-a/', ROOT + 'school-b/'
        policy = {**POLICY, 'scopes': POLICY['scopes'] + [
            {'id': 'school-a', 'url': school_a, 'kind': 'institution'},
            {'id': 'school-b', 'url': school_b, 'kind': 'institution'}],
            'edges': POLICY['edges'] + [['institution', 'school-a'], ['institution', 'school-b']]}
        def component(path):
            return ('<div class="docman_document" itemtype="https://schema.org/CreativeWork">'
                    f'<a href="{path}" data-id="100"><span itemprop="name">Same title</span></a>'
                    '<time itemprop="datePublished" datetime="2032-11-10">10 Novembro 2032</time></div>')
        pages = {ROOT: f'<a href="{school_a}">Escola A</a><a href="{school_b}">Escola B</a>',
                 school_a: '<a href="event">Edital 7/2032</a>',
                 school_b: '<a href="event">Edital 8/2032</a>',
                 school_a + 'event': component('a.pdf') + '<a href="page2" rel="next">Próxima</a>',
                 school_a + 'page2': component('alias-a.pdf'),
                 school_b + 'event': component('b.pdf'),
                 school_a + 'a.pdf': b'%PDF-1.4 a', school_b + 'b.pdf': b'%PDF-1.4 b'}
        report, requested = graph_run(pages, policy)
        self.assertEqual(report['status'], 'complete_supported_graph')
        self.assertEqual(len(report['documents']), 2)
        self.assertEqual(report['acquired_documents'], 2)
        self.assertIn(school_b + 'b.pdf', requested)
        self.assertNotIn(school_a + 'alias-a.pdf', requested)
        self.assertEqual({doc['provider_namespace'] for doc in report['documents']}, {school_a, school_b})
        self.assertEqual({doc['attachments'][0]['sha256'] for doc in report['documents']},
                         {receipt(school_a + 'a.pdf', pages[school_a + 'a.pdf'])['sha256'],
                          receipt(school_b + 'b.pdf', pages[school_b + 'b.pdf'])['sha256']})
        self.assertEqual(sorted(len(doc['listing_origins']) for doc in report['documents']), [1, 2])
        renamed = {**policy, 'scopes': [dict(scope, id='renamed-a') if scope['id'] == 'school-a' else scope
                                      for scope in policy['scopes']],
                   'edges': [[('renamed-a' if part == 'school-a' else part) for part in edge]
                             for edge in policy['edges']]}
        second, _ = graph_run(pages, renamed)
        self.assertEqual([doc['publication_id'] for doc in report['documents']],
                         [doc['publication_id'] for doc in second['documents']])

    def test_equal_source_scopes_are_rejected_before_requests(self):
        for first, second in [(ROOT, ROOT), (ROOT + 'school', ROOT + 'school/')]:
            with self.subTest(first=first, second=second):
                scopes = POLICY['scopes'] if first == ROOT else POLICY['scopes'] + [
                    {'id': 'original-school', 'url': first, 'kind': 'institution'}]
                policy = {**POLICY, 'scopes': scopes + [
                    {'id': 'ambiguous', 'url': second, 'kind': 'institution'}]}
                with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                    graph_run({ROOT: '<p>Institution</p>'}, policy)

    def test_redirected_event_alias_keeps_query_identity_and_rejects_competing_query(self):
        original = BANK + 'old?selection=7'
        final = BANK + 'view?selection=7'
        competing = BANK + 'view?selection=8'
        redirected = receipt(final, f'<li>10/11/2032 <a href="{final}&publication=100">Resultados</a></li>'
                                    f'<li>10/11/2032 <a href="{competing}">Resultados</a></li>')
        redirected.update(requested_url=original, hops=[{'url': original, 'status': 301},
                                                       {'url': final, 'status': 200}])
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: f'<a href="{original}">Edital 7/2032</a>', original: redirected,
                 final + '&publication=100': '<a href="download?id=123">Download</a>',
                 BANK + 'download?id=123': b'%PDF-1.4 correct'}
        report, requested = graph_run(pages)
        self.assertEqual(report['acquired_documents'], 1)
        self.assertNotIn(competing, requested)
        self.assertEqual(report['documents'][0]['listing_url'], final)
        self.assertTrue(any(gap['url'] == competing for gap in report['gaps']))

    def test_transport_approved_redirect_cannot_replace_selected_event_query(self):
        selected = BANK + 'view?event=7'
        other = BANK + 'view?event=8'
        redirected = receipt(other, '<li>10/11/2032 <a href="other.pdf">Anexo</a></li>')
        redirected.update(requested_url=selected, hops=[{'url': selected, 'status': 302},
                                                       {'url': other, 'status': 200}])
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: f'<a href="{selected}">Edital 7/2032</a>', selected: redirected}
        report, requested = graph_run(pages)
        self.assertEqual(report['documents'], [])
        self.assertNotIn(BANK + 'other.pdf', requested)
        self.assertTrue(any('Redirect changes selected event query' in gap['reason'] for gap in report['gaps']))

    def test_dated_html_intermediary_redirect_cannot_replace_its_query(self):
        selected = BANK + 'view?internal=A'
        other = BANK + 'view?internal=B'
        redirected = receipt(other, '<a href="other.pdf">Download</a>')
        redirected.update(requested_url=selected, hops=[{'url': selected, 'status': 302},
                                                       {'url': other, 'status': 200}])
        pages = {ROOT: f'<a href="{SCHOOL}">Instituto de Ciências</a>',
                 SCHOOL: '<a href="event">Edital 7/2032</a>',
                 SCHOOL + 'event': f'<li>10/11/2032 <a href="{selected}">Clique aqui</a></li>',
                 selected: redirected}
        report, requested = graph_run(pages)
        self.assertEqual(report['acquired_documents'], 0)
        self.assertEqual(len(report['documents']), 1)
        self.assertEqual(report['documents'][0]['download_status'], 'blocked')
        self.assertNotIn(BANK + 'other.pdf', requested)
        self.assertTrue(any('Redirect changes selected event query' in gap['reason'] for gap in report['gaps']))

    def test_live_redirect_boundary_checks_before_request_and_caps_hops(self):
        class Response:
            length = 0
            def __init__(self, status, location):
                self.status, self.location, self.consumed = status, location, False
            def getheader(self, name, default=None):
                return {'Location': self.location, 'Content-Type': 'text/html'}.get(name, default)
            def read1(self, count):
                if self.consumed:
                    return b''
                self.consumed = True
                return b'<p>Official</p>'
            def close(self):
                pass
        calls, routes = [], {}
        class Connection:
            def __init__(self, host, timeout):
                self.host = host
            def request(self, method, path, headers):
                self.url = 'https://' + self.host + path
                calls.append(self.url)
            def getresponse(self):
                return Response(*routes[self.url])
            def close(self):
                pass
        boundary = scoped_fetcher(POLICY, connection_factory=Connection)
        def read():
            return boundary(BANK + 'old', [BANK + 'old'], time.monotonic() + 10, max_bytes=1000)
        routes.update({BANK + 'old': (301, '/final'), BANK + 'final': (200, None)})
        result = read()
        self.assertEqual(result['url'], BANK + 'final')
        self.assertEqual(calls, [BANK + 'old', BANK + 'final'])
        for target in ['https://evil.org.br/', ACCOUNT]:
            calls.clear()
            routes[BANK + 'old'] = (302, target)
            with self.assertRaises(ValueError):
                read()
            self.assertEqual(calls, [BANK + 'old'])
        calls.clear()
        routes[BANK + 'old'] = (301, '/old')
        with self.assertRaisesRegex(ValueError, 'loop'):
            read()
        self.assertEqual(calls, [BANK + 'old'])
        calls.clear()
        routes.update({BANK + name: (301, '/' + following)
                       for name, following in zip(['old', 'a', 'b', 'c'], ['a', 'b', 'c', 'd'])})
        with self.assertRaisesRegex(ValueError, 'hop limit'):
            read()
        self.assertEqual(len(calls), 4)

    def test_navigation_redirects_check_every_destination_and_only_return_html(self):
        scoped_path = BANK + 'separate/'
        policy = {**POLICY, 'scopes': [*POLICY['scopes'], {'id': 'separate', 'url': scoped_path, 'kind': 'organizer'}],
                  'edges': [*POLICY['edges'], ['organizer', 'separate'], ['organizer', 'school']]}
        query = '?feed=one%2Ftwo'
        initial = BANK + 'old' + query
        alias = BANK + 'first' + query
        final = BANK + 'final' + query
        pages = {initial: (302, '/first' + query, 'text/html'), alias: (302, 'final' + query, 'text/html'),
                 final: (200, None, 'text/html')}
        calls = []

        def hop(url, deadline, *, max_bytes):
            calls.append(url)
            status, location, medium = pages[url]
            response = BytesIO(b'<p>Official</p>')
            response.length, response.status = 0, status
            response.getheader = {'Location': location, 'Content-Type': medium}.get
            return response

        fetch = scoped_fetcher(policy, hop_fetcher=hop)
        result = fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
        self.assertEqual(calls, [initial, alias, final])
        self.assertEqual((result['requested_url'], result['url']), (initial, final))
        validate_hops(result, initial, policy, redirects='navigation')

        for denied in (SCHOOL + query, scoped_path + query, '/final?feed=one%2ftwo',
                       'http://organizer.org.br/final' + query, 'https://127.0.0.1/', '/%2e%2e/other' + query):
            with self.subTest(denied=denied):
                calls.clear()
                pages[alias] = (302, denied, 'text/html')
                with self.assertRaises(ValueError):
                    fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
                self.assertEqual(calls, [initial, alias])

        calls.clear()
        with self.assertRaisesRegex(ValueError, 'Direct source receipt required'):
            fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='direct')
        self.assertEqual(calls, [initial])
        with self.assertRaisesRegex(ValueError, 'preserve the reviewed source scope and query'):
            changed_query = {**result, 'url': BANK + 'final?feed=2',
                             'hops': [*result['hops'][:-1], {'url': BANK + 'final?feed=2', 'status': 200}]}
            validate_hops(changed_query, initial, policy, redirects='navigation')

        pages[alias] = (302, 'final' + query, 'text/html')
        pages[final] = (200, None, 'application/pdf')
        with self.assertRaisesRegex(ValueError, 'Redirected navigation requires HTML'):
            fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
        with self.assertRaisesRegex(ValueError, 'Redirected navigation requires HTML'):
            validate_hops({**result, 'content_type': 'application/pdf'}, initial, policy, redirects='navigation')

    def test_ambiguous_navigation_paths_cannot_alias_a_restricted_scope(self):
        restricted = {'id': 'restricted-path', 'url': BANK + 'private/', 'kind': 'restricted'}
        policy = {**POLICY, 'scopes': [*POLICY['scopes'], restricted]}
        initial, calls = BANK + 'directory', []

        def hop(url, deadline, *, max_bytes):
            calls.append(url)
            response = BytesIO()
            response.status = 302
            response.getheader = {'Location': destination}.get
            return response

        fetch = scoped_fetcher(policy, hop_fetcher=hop)
        self.assertEqual(scope_for(policy, BANK + 'private/item')['kind'], 'restricted')
        error = 'Navigation redirect path has ambiguous syntax'
        for path in ('%70rivate/item', 'private%2Fitem', '/private/item', 'private;mode=1/item'):
            with self.subTest(path=path):
                destination = BANK + path
                self.assertEqual(scope_for(policy, destination)['id'], 'organizer')
                calls.clear()
                with self.assertRaisesRegex(ValueError, error):
                    fetch(destination, [destination], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
                self.assertEqual(calls, [])
                with self.assertRaisesRegex(ValueError, error):
                    fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
                self.assertEqual(calls, [initial])

                body = receipt(destination, '<p>HTML</p>')
                with self.assertRaisesRegex(ValueError, error):
                    validate_hops(body, destination, policy, redirects='navigation')
                body.update(requested_url=initial, hops=[{'url': initial, 'status': 302}, *body['hops']])
                with self.assertRaisesRegex(ValueError, error):
                    validate_hops(body, initial, policy, redirects='navigation')

        destination = 'private//item'
        calls.clear()
        with self.assertRaisesRegex(ValueError, error):
            fetch(initial, [initial], time.monotonic() + 10, max_bytes=1000, redirects='navigation')
        self.assertEqual(calls, [initial])

    def test_retained_official_replay_finds_six_required_identities_without_account_io(self):
        from rebuild.core.encoding import digest
        directory = Path(__file__).parent
        capture = directory / 'fixtures/inb-ufmg-handoff'
        configuration = json.loads((directory / 'handoff_directory_sources.json').read_bytes())
        manifest = json.loads((capture / 'manifest.json').read_bytes())
        for root in configuration['roots']:
            authority = next(row for row in manifest['authorities'] if row['url'] == root['provenance_url'])
            raw = (capture / authority['file']).read_bytes()
            self.assertEqual(digest(raw), root['provenance_sha256'])
            self.assertIn(root['url'].removeprefix('https://').rstrip('/').encode(), raw)
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'first'
            result = run_directories(configuration, output, ('2026-11-09', '2026-11-15'),
                                     fetcher=retained_fetcher(capture))
            self.assertEqual(result, {'roots': 2, 'reports': 2, 'additional_candidates': 7, 'status': 'bounded'})
            candidates = [json.loads(line) for line in (output / 'candidates.jsonl').read_bytes().splitlines()]
            report = json.loads((output / 'handoff.json').read_bytes())
            inb = [row for row in candidates if row['source_id'] == 'inb-institution']
            icb = [row for row in candidates if row['source_id'] == 'ufmg-institution']
            self.assertTrue(all(row['lane'] == 'federal' for row in candidates))
            self.assertTrue(all(row['notice_locator']['source_kind'] == 'institution_directory' for row in candidates))
            self.assertTrue(all(row['issuer'] is None for row in candidates))
            self.assertEqual(len(inb), 5)
            self.assertEqual(len(icb), 2)
            self.assertTrue(all(row['download_status'] == 'acquired' for row in icb))
            self.assertEqual({row['publication_date'] for row in icb}, {'2026-11-10', '2026-11-11'})
            self.assertTrue(all(row['provider_id']['protocol'] == 'docman' for row in icb))
            restricted = next(row for row in inb if row.get('access_status') == 'restricted_listing_only')
            self.assertEqual(restricted['publication_date'], '2026-11-11')
            self.assertEqual(restricted['inspection_level'], 'metadata')
            self.assertIsNone(restricted['attachment_sha256'])
            self.assertEqual(sum(row['download_status'] == 'acquired' for row in inb), 4)
            self.assertTrue(any('COMUNICADO' == row['title'] and row['publication_date'] == '2026-11-10' for row in inb))
            self.assertTrue(all('portal.conhecimento.fgv.br' not in url
                                for item in report['reports'] for url in item['receipts']))
            replay = Path(scratch) / 'second'
            run_directories(configuration, replay, ('2026-11-09', '2026-11-15'), fetcher=retained_fetcher(capture))
            self.assertEqual((output / 'candidates.jsonl').read_bytes(), (replay / 'candidates.jsonl').read_bytes())


if __name__ == '__main__':
    unittest.main()
