"""Offline boundary and discovery regressions; fixture event IDs never enter runtime."""
import unittest
from rebuild.blind.handoff import DEFAULT_LIMITS, discover, notice_urls
from rebuild.blind.handoff_html import ListingHTML
from rebuild.blind.handoff_trust import edge_allowed
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest

POLICY = {'version': 1, 'scopes': [
    {'id': 'diario', 'url': 'https://diario.gov.br/', 'kind': 'notice'},
    {'id': 'orgao', 'url': 'https://orgao.gov.br/concursos/', 'kind': 'institution'},
    {'id': 'banca', 'url': 'https://banca.org.br/events/', 'kind': 'organizer'},
    {'id': 'files', 'url': 'https://files.org.br/public/', 'kind': 'attachment'}],
    'edges': [['diario', 'orgao'], ['orgao', 'banca'], ['banca', 'files']]}
ROOT = 'https://orgao.gov.br/concursos/'
EVENT = 'https://orgao.gov.br/concursos/edicao'
NOTICE = {'url': 'https://diario.gov.br/edicao/10', 'sha256': 'a' * 64,
          'text': 'Edital nº 7/2026 do Concurso Público: https://orgao.gov.br/concursos/',
          'locator': {'page': 39, 'text_start': 12, 'text_end': 100}}
WINDOW = ('2026-11-09', '2026-11-15')


def receipt(url, body, medium='text/html'):
    raw = body.encode() if isinstance(body, str) else body
    return {'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}],
            'content_type': medium, 'retrieved_at': '2026-11-17T01:00:00+00:00',
            'sha256': digest(raw), 'raw': raw}


class HandoffTests(unittest.TestCase):
    def run_graph(self, pages, policy=POLICY, **options):
        self.requested = []
        def fetcher(url, allowed, deadline, *, max_bytes):
            self.requested.append(url)
            if url not in pages:
                raise OSError('Fixture endpoint unavailable')
            value = pages[url]
            if isinstance(value, dict):
                return value
            return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')
        return discover(NOTICE, policy, WINDOW, fetcher=fetcher, **options)[0]

    def graph(self, body):
        return {ROOT: '<a href="edicao">Concurso Público 007/2026</a>', EVENT: body}

    def test_notice_printed_url_and_exact_offsets(self):
        text = 'Listagens em www.\norgao.gov.br/concursos/. Outro texto.'
        link = notice_urls(text)[0]
        self.assertEqual(link['url'], 'https://www.orgao.gov.br/concursos/')
        self.assertEqual(text[link['start']:link['end']], link['text'])

    def test_generic_caption_through_intermediary_and_cross_host_file(self):
        pages = self.graph('<div class="document">10/11/2026 <a href="https://banca.org.br/events/view">Clique aqui</a></div>')
        pages['https://banca.org.br/events/view'] = '<a href="https://files.org.br/public/blob">Download</a>'
        pages['https://files.org.br/public/blob'] = b'%PDF-1.4 test'
        report = self.run_graph(pages)
        self.assertEqual(len(report['documents']), 1)
        self.assertEqual(report['documents'][0]['publication_date'], '2026-11-10')
        self.assertEqual(report['documents'][0]['notice_sha256'], NOTICE['sha256'])
        self.assertEqual(len(report['edges']), 4)
        self.assertEqual(report['status'], 'complete_supported_graph')

    def test_date_window_filters_before_download_and_does_not_inherit_page_header(self):
        pages = self.graph('<h1>10/11/2026</h1><ul><li>08/11/2026 <a href="old.pdf">Anexo</a></li>'
                           '<li>16/11/2026 <a href="future.pdf">Anexo</a></li>'
                           '<li><a href="unknown.pdf">Anexo</a></li></ul>')
        report = self.run_graph(pages)
        self.assertNotIn(ROOT + 'old.pdf', self.requested)
        self.assertNotIn(ROOT + 'future.pdf', self.requested)
        self.assertEqual(report['documents'], [])
        self.assertTrue(any('date unavailable' in gap['reason'] for gap in report['gaps']))

    def test_pagination_is_followed_and_request_limit_is_explicit(self):
        pages = self.graph('<a rel="next" href="page2">Próxima</a>')
        pages[ROOT + 'page2'] = '<li>10/11/2026 <a href="a.pdf">Abrir</a></li>'
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 one'
        report = self.run_graph(pages)
        self.assertEqual(len(report['documents']), 1)
        limits = {**DEFAULT_LIMITS, 'requests': 2}
        bounded = self.run_graph(pages, limits=limits)
        self.assertEqual(bounded['status'], 'bounded')
        self.assertEqual(bounded['requests'], 2)

    def test_url_dedup_preserves_edges_and_content_dedup_preserves_origins(self):
        pages = self.graph('<li>10/11/2026 <a href="a.pdf#one">A</a><a href="a.pdf#two">B</a>'
                           '<a href="b.pdf">C</a></li>')
        pages[ROOT + 'a.pdf'] = pages[ROOT + 'b.pdf'] = b'%PDF-1.4 same'
        report = self.run_graph(pages)
        self.assertEqual(self.requested.count(ROOT + 'a.pdf'), 1)
        self.assertEqual(len(report['documents']), 2)
        self.assertEqual(len({doc['content_id'] for doc in report['documents']}), 1)
        self.assertEqual(len([edge for edge in report['edges'] if edge['kind'] == 'document']), 3)

    def test_failure_retains_prior_document_and_discovered_failed_edge(self):
        pages = self.graph('<li>10/11/2026 <a href="a.pdf">A</a></li><li>10/11/2026 <a href="missing.pdf">B</a></li>')
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 retained'
        report = self.run_graph(pages)
        self.assertEqual(len(report['documents']), 2)
        self.assertEqual(report['acquired_documents'], 1)
        missing = next(document for document in report['documents'] if document['official_url'].endswith('missing.pdf'))
        self.assertEqual(missing['download_status'], 'blocked')
        self.assertNotIn('content_id', missing)
        self.assertNotIn('evidence_sha256', missing)
        self.assertEqual(report['status'], 'incomplete')
        self.assertTrue(any(edge['url'] == ROOT + 'missing.pdf' for edge in report['edges']))
        self.assertTrue(any(gap['url'] == ROOT + 'missing.pdf' for gap in report['gaps']))

    def test_invalid_date_is_isolated_to_its_row(self):
        pages = self.graph('<li>31/02/2026 <a href="bad.pdf">A</a></li><li>10/11/2026 <a href="good.pdf">B</a></li>')
        pages[ROOT + 'good.pdf'] = b'%PDF-1.4 good'
        report = self.run_graph(pages)
        self.assertEqual(len(report['documents']), 1)
        self.assertTrue(any('Invalid calendar' in gap['reason'] for gap in report['gaps']))

    def test_oversized_pdf_keeps_dated_discovery_without_body_hash(self):
        pages = self.graph('<li>10/11/2026 <a href="large.pdf">Clique aqui</a></li>')
        pages[ROOT + 'large.pdf'] = b'%PDF-1.4' + b'x' * 100
        report = self.run_graph(pages, limits={**DEFAULT_LIMITS, 'response_bytes': 100})
        self.assertEqual(len(report['documents']), 1)
        self.assertEqual(report['acquired_documents'], 0)
        self.assertNotIn('content_id', report['documents'][0])
        self.assertEqual(report['documents'][0]['listing_row'], '10/11/2026 Clique aqui')
        self.assertEqual(report['documents'][0]['download_status'], 'bounded')

    def test_pagination_cycle_is_reported(self):
        pages = self.graph('<a href="page2" rel="next">Próxima</a>')
        pages[ROOT + 'page2'] = '<a href="edicao" rel="next">Próxima</a>'
        report = self.run_graph(pages)
        self.assertTrue(any('Pagination loop' in gap['reason'] for gap in report['gaps']))

    def test_numbered_pagination_is_bounded_and_followed(self):
        pages = self.graph('<ul class="pagination"><li><a href="page2">2</a></li></ul>')
        pages[ROOT + 'page2'] = '<li>10/11/2026 <a href="a.pdf">Abrir</a></li>'
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 numbered'
        report = self.run_graph(pages)
        self.assertEqual(report['acquired_documents'], 1)

    def test_scripts_alongside_static_documents_keep_dynamic_coverage_gap(self):
        pages = self.graph('<li>10/11/2026 <a href="a.pdf">Abrir</a></li><script src="more.js"></script>')
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 static'
        report = self.run_graph(pages)
        self.assertEqual(report['acquired_documents'], 1)
        self.assertEqual(report['status'], 'incomplete')
        self.assertTrue(any('pagination unassessed' in gap['reason'] for gap in report['gaps']))

    def test_issuer_navigation_does_not_authorize_other_editions(self):
        pages = {ROOT: '<a href="index">Concursos Públicos</a>', ROOT + 'index':
                 '<a href="wrong">Concurso Público 8/2026</a><a href="edicao">Concurso Público 7/2026</a>',
                 EVENT: '<li>10/11/2026 <a href="a.pdf">Anexo</a></li>'
                        '<li>10/11/2026 <a href="wrong.pdf">Edital 8/2026</a></li>',
                 ROOT + 'a.pdf': b'%PDF-1.4 one'}
        report = self.run_graph(pages)
        self.assertEqual(len(report['documents']), 1)
        self.assertNotIn(ROOT + 'wrong', self.requested)
        self.assertNotIn(ROOT + 'wrong.pdf', self.requested)

    def test_same_issuer_caption_alone_does_not_establish_event(self):
        pages = {ROOT: '<a href="index">Concurso Público orgao</a>', ROOT + 'index':
                 '<li>10/11/2026 <a href="wrong.pdf">orgao Concurso Público 8/2026</a></li>'}
        report = self.run_graph(pages)
        self.assertEqual(report['documents'], [])
        self.assertNotIn(ROOT + 'wrong.pdf', self.requested)

    def test_js_shell_reports_gap(self):
        report = self.run_graph({ROOT: '<div id="app"></div><script src="app.js"></script>'})
        self.assertEqual(report['status'], 'blocked')
        self.assertTrue(any('JavaScript not executed' in gap['reason'] for gap in report['gaps']))

    def test_static_attachments_survive_conflicting_unused_input_names(self):
        body = ('<form action="https://account.example.org/login">'
                '<input name="generic-field" name="account-field" type="password" /></form>'
                '<li>10/11/2026 <a href="a.pdf">Anexo</a></li>')
        pages = self.graph(body)
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 retained'
        report = self.run_graph(pages)
        self.assertEqual(self.requested, [ROOT, EVENT, ROOT + 'a.pdf'])
        self.assertEqual(report['acquired_documents'], 1)
        self.assertEqual(report['receipts'][EVENT]['sha256'], digest(body.encode()))
        self.assertTrue(any('forms/embedded controls unexecuted' in gap['reason'] for gap in report['gaps']))
        with self.assertRaisesRegex(ValueError, 'Conflicting duplicate HTML attributes'):
            ListingHTML(body)

    def test_static_handoff_blocks_conflicts_in_link_and_selector_attributes(self):
        for markup in ('<a href="a.pdf" href="different.pdf">Anexo</a>',
                       '<a href="a.pdf" data-id="2" data-id="3">Anexo</a>',
                       '<div class="document" class="row"></div>',
                       '<input id="first" id="second" name="unused" name="alias" />',
                       '<input itemprop="name" itemprop="datePublished" />',
                       '<form action="search" action="other"></form>'):
            with self.subTest(markup=markup):
                pages = self.graph(markup + '<li>10/11/2026 <a href="a.pdf">Anexo</a></li>')
                report = self.run_graph(pages)
                self.assertEqual(self.requested, [ROOT, EVENT])
                self.assertEqual(report['documents'], [])
                self.assertTrue(any('Conflicting duplicate HTML attributes' == gap['reason'] for gap in report['gaps']))

    def test_rejects_cross_host_and_same_host_scope_escape(self):
        pages = self.graph('<li>10/11/2026 <a href="https://files.org.br/public/a.pdf">Anexo</a></li>'
                           '<li>10/11/2026 <a href="https://orgao.gov.br/private/a.pdf">Anexo</a></li>')
        report = self.run_graph(pages)
        self.assertEqual(self.requested, [ROOT, EVENT])
        self.assertTrue(any('relationship not approved' in gap['reason'] for gap in report['gaps']))
        self.assertTrue(any('outside approved source scopes' in gap['reason'] for gap in report['gaps']))

    def test_redirect_escape_receipt_is_rejected(self):
        fake = receipt(EVENT, '<a href="a.pdf">Download</a>')
        fake['url'] = 'https://evil.org.br/a'
        pages = self.graph('')
        pages[EVENT] = fake
        report = self.run_graph(pages)
        self.assertTrue(any('redirects are unsupported' in gap['reason'] for gap in report['gaps']))

    def test_path_encoded_escape_and_lookalike_host_rejected(self):
        for url in ['https://orgao.gov.br/concursos/%252e%252e/a',
                    'https://orgao.gov.br/concursos/%5cprivate',
                    'https://orgao.gov.br.evil.org/concursos/a']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                edge_allowed(POLICY, ROOT, canonical_url(url))

    def test_div_date_row_supported_without_leaking_sibling_date(self):
        rows = list(ListingHTML('<div class="files-horizontal">10/11/2026 <a href="a">Abrir</a></div>'
                                '<div class="files-horizontal">11/11/2026 <a href="b">Abrir</a></div>').rows())
        self.assertEqual([row['date'] for row in rows], ['2026-11-10', '2026-11-11'])

    def test_competing_query_event_cannot_inherit_selected_event_authority(self):
        selected = 'https://banca.org.br/events/view?event=7'
        other = 'https://banca.org.br/events/view?event=8'
        pages = {ROOT: f'<a href="{selected}">Concurso Público 7/2026</a>',
                 selected: f'<li>10/11/2026 <a href="{other}">Resultados</a></li>',
                 other: '<a href="https://files.org.br/public/other.pdf">Download</a>',
                 'https://files.org.br/public/other.pdf': b'%PDF-1.4 other event'}
        report = self.run_graph(pages)
        self.assertEqual(report['documents'], [])
        self.assertNotIn(other, self.requested)
        self.assertTrue(any('event' in gap['reason'].lower() and gap['url'] == other
                            for gap in report['gaps']))

    def test_event_query_identity_is_not_tied_to_a_parameter_name(self):
        for key in ['id', 'selection', 'edition-token']:
            for query in [f'{key}=8', f'{key}=7&{key}=8', 'unrelated=7']:
                with self.subTest(key=key, query=query):
                    selected = f'https://banca.org.br/events/view?{key}=7'
                    other = 'https://banca.org.br/events/view?' + query
                    pages = {ROOT: f'<a href="{selected}">Concurso Público 7/2026</a>',
                             selected: f'<li>10/11/2026 <a href="{other}">Clique aqui</a></li>'}
                    report = self.run_graph(pages)
                    self.assertEqual(report['documents'], [])
                    self.assertNotIn(other, self.requested)
                    self.assertTrue(any(gap['url'] == other for gap in report['gaps']))

    def test_query_attachment_and_intermediary_keep_event_values_without_reusing_document_ids(self):
        selected = 'https://banca.org.br/events/view?id=7'
        intermediary = 'https://banca.org.br/events/view?id=7&publication=100'
        attachment = 'https://banca.org.br/events/download?id=123'
        pages = {ROOT: f'<a href="{selected}">Concurso Público 7/2026</a>',
                 selected: f'<li>10/11/2026 <a href="{intermediary}">Resultados</a></li>',
                 intermediary: f'<a href="{attachment}">Download</a>',
                 attachment: b'%PDF-1.4 correct attachment'}
        report = self.run_graph(pages)
        self.assertEqual(report['status'], 'complete_supported_graph')
        self.assertEqual(report['acquired_documents'], 1)
        self.assertEqual(report['documents'][0]['attachments'][0]['sha256'], digest(pages[attachment]))
        self.assertEqual(report['documents'][0]['publication_date'], '2026-11-10')

    def test_pagination_preserves_event_query_but_cannot_switch_its_value(self):
        selected = 'https://banca.org.br/events/view?choice=7'
        following = selected + '&page=2'
        competing = 'https://banca.org.br/events/view?choice=8&page=3'
        pages = {ROOT: f'<a href="{selected}">Concurso Público 7/2026</a>',
                 selected: f'<a href="{following}" rel="next">Próxima</a>',
                 following: '<li>10/11/2026 <a href="own.pdf">Anexo</a></li>'
                            f'<a href="{competing}" rel="next">Próxima</a>',
                 'https://banca.org.br/events/own.pdf': b'%PDF-1.4 correct'}
        report = self.run_graph(pages)
        self.assertEqual(report['acquired_documents'], 1)
        self.assertNotIn(competing, self.requested)
        self.assertTrue(any(gap['url'] == competing for gap in report['gaps']))

    def test_generic_sibling_entry_requires_event_scope_proof(self):
        selected = 'https://banca.org.br/events/selected'
        other = 'https://banca.org.br/events/opaque-other'
        pages = {ROOT: f'<a href="{selected}">Concurso Público 7/2026</a>',
                 selected: f'<li>10/11/2026 <a href="{other}">Resultados</a></li>'}
        report = self.run_graph(pages)
        self.assertEqual(report['documents'], [])
        self.assertNotIn(other, self.requested)
        self.assertTrue(any('authority' in gap['reason'].lower() for gap in report['gaps']))

    def test_institution_delegation_learns_an_independent_organizer_event_identity(self):
        selected = 'https://banca.org.br/events/view?selection=opaque-A'
        other = 'https://banca.org.br/events/view?selection=opaque-B'
        pages = self.graph(f'<a href="{selected}">Concurso Público 7/2026</a>')
        pages[selected] = (f'<li>10/11/2026 <a href="{other}">Clique aqui</a></li>'
                           '<li>10/11/2026 <a href="own.pdf">Lista</a></li>')
        pages['https://banca.org.br/events/own.pdf'] = b'%PDF-1.4 correct'
        report = self.run_graph(pages)
        self.assertEqual(report['acquired_documents'], 1)
        self.assertNotIn(other, self.requested)
        selected_edge = next(edge for edge in report['edges'] if edge['url'] == selected)
        self.assertEqual(selected_edge['event_urls'], [EVENT, selected])

    def test_dated_html_intermediary_binds_its_query_before_inheriting_to_children(self):
        for suffix in ['', '&preview']:
            with self.subTest(suffix=suffix):
                selected = 'https://banca.org.br/events/view?internal=A' + suffix
                other = 'https://banca.org.br/events/view?internal=B' + suffix
                attachment = 'https://banca.org.br/events/download?id=123'
                pages = self.graph(f'<li>10/11/2026 <a href="{selected}">Clique aqui</a></li>')
                pages[selected] = (f'<li>10/11/2026 <a href="{other}">Clique aqui</a></li>'
                                   f'<a href="{attachment}">Download</a>')
                pages[other] = '<a href="https://files.org.br/public/other.pdf">Download</a>'
                pages['https://files.org.br/public/other.pdf'] = b'%PDF-1.4 other event'
                pages[attachment] = b'%PDF-1.4 correct'
                report = self.run_graph(pages)
                self.assertEqual(len(report['documents']), 1)
                self.assertEqual(report['acquired_documents'], 1)
                self.assertNotIn(other, self.requested)
                self.assertNotIn('https://files.org.br/public/other.pdf', self.requested)
                self.assertEqual(report['documents'][0]['attachments'][0]['sha256'], digest(pages[attachment]))
                self.assertTrue(any(gap['url'] == other for gap in report['gaps']))

    def test_undated_ordinary_and_restricted_attachments_keep_edges_and_gaps(self):
        for kind in ['attachment', 'restricted']:
            with self.subTest(kind=kind):
                policy = {**POLICY, 'scopes': [dict(scope, kind=kind) if scope['id'] == 'files' else scope
                                             for scope in POLICY['scopes']],
                          'edges': POLICY['edges'] + [['orgao', 'files']]}
                undated = 'https://files.org.br/public/undated.pdf'
                pages = self.graph('<h1>10/11/2026</h1><li>10/11/2026 <a href="good.pdf">Lista</a></li>'
                                   f'<li><a href="{undated}">Anexo</a></li>')
                pages[ROOT + 'good.pdf'] = b'%PDF-1.4 retained'
                report = self.run_graph(pages, policy=policy)
                self.assertEqual(report['status'], 'incomplete')
                self.assertEqual(len(report['documents']), 1)
                self.assertEqual(report['acquired_documents'], 1)
                self.assertNotIn(undated, self.requested)
                edge = next(edge for edge in report['edges'] if edge['url'] == undated)
                self.assertIsNone(edge['date'])
                self.assertTrue(any(gap['url'] == undated and 'date' in gap['reason'] for gap in report['gaps']))

    def test_matching_edital_does_not_authorize_undated_institution_attachment_download(self):
        for path in ['undated.pdf', 'download?id=100']:
            with self.subTest(path=path):
                undated = ROOT + path
                pages = self.graph('<li>10/11/2026 <a href="good.pdf">Lista</a></li>'
                                   f'<li><a href="{undated}">Anexo Edital 7/2026</a></li>')
                pages[ROOT + 'good.pdf'] = b'%PDF-1.4 retained'
                report = self.run_graph(pages)
                self.assertEqual(report['status'], 'incomplete')
                self.assertEqual(report['acquired_documents'], 1)
                self.assertNotIn(undated, self.requested)
                self.assertIsNone(next(edge['date'] for edge in report['edges'] if edge['url'] == undated))
                self.assertTrue(any(gap['url'] == undated and 'date' in gap['reason'] for gap in report['gaps']))


if __name__ == '__main__':
    unittest.main()
