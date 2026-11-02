import json
import os
import tempfile
import unittest
from unittest.mock import patch

from backend.collectors.documents import publication_link_rank, read_document,enrich_observation
from tests.collector_config import register_source


class ConfiguredDocumentTest(unittest.TestCase):
    def test_focused_organizer_page_does_not_expand_into_its_national_directory(self):
        from backend.collectors.documents import discovered_links
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        parent = 'https://organizer.org.br/concursos/current'
        context = {'source_definition': source, 'source_authorities': [{'url': parent, 'role': 'organizer',
                   'discovered_from': source['url'], 'evidence': 'Banca organizadora'}]}
        links = [('https://organizer.org.br/concursos/novos', 'Novos concursos'),
                 (parent + '/editais', 'Editais'), (parent + '/edital.pdf', 'Edital de abertura')]
        documents, _, related = discovered_links(source['id'], parent, links, context)
        self.assertEqual([item['url'] for item in documents], [parent + '/edital.pdf'])
        self.assertEqual([item['url'] for item in related], [parent + '/editais'])

    def test_named_organizer_link_uses_its_explicit_paragraph_declaration(self):
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        body = b'<main><p>Inscricoes pelo site da banca organizadora <a href="https://organizer.org.br/concursos/current">Instituto Exemplo</a>.</p><p><a href="https://unrelated.org.br/">Outro site</a></p></main>'
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
        self.assertEqual([item['url'] for item in document['bank_links']], ['https://organizer.org.br/concursos/current'])

        self.assertEqual(len(document['source_authorities']), 1)
        self.assertEqual(document['source_authorities'][0]['role'], 'organizer')

    def test_banca_declaration_does_not_authorize_an_earlier_gazette_link(self):
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        body = b'<main><p>Edital publicado no <a href="https://gazette.org.br/edital-2026">Diario Oficial</a>. Inscricoes no site da banca <a href="https://organizer.org.br/concursos/current">Instituto Exemplo</a>.</p></main>'
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
        self.assertEqual([item['url'] for item in document['bank_links']], ['https://organizer.org.br/concursos/current'])
        roles = {item['url']: item['role'] for item in document['source_authorities']}
        self.assertEqual(roles['https://gazette.org.br/edital-2026'], 'gazette')

    def test_embedded_pdf_is_discovered_with_its_official_authority_chain(self):
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        body = b'<main>Concurso atual<iframe title="Edital" src="/viewer?file=%2Fdocs%2Fedital.pdf"></iframe></main>'
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
        self.assertEqual(document['linked_documents'][0]['url'], 'https://publisher.org.br/docs/edital.pdf')

    def test_existing_viewer_resource_exposes_its_pdf_without_inventing_a_url(self):
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        viewer = 'https://publisher.org.br/viewer?file=%2Fdocs%2Fedital.pdf'
        with patch('backend.collectors.documents.fetch', return_value=b'<main>Visualizador PDF</main>'):
            document = read_document(source['id'], viewer)
        self.assertEqual(document['linked_documents'][0]['url'], 'https://publisher.org.br/docs/edital.pdf')

    def test_nested_archive_pagination_is_not_lost_during_document_discovery(self):
        source = register_source('https://publisher.org.br/concursos/', role='institution')
        body = b'<main>Concursos<a rel="next" href="/page/2/">Proxima</a></main>'
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
        self.assertIn('https://publisher.org.br/page/2/', [item['url'] for item in document['related_pages']])

    def test_isolated_act_issuer_authorizes_its_literal_official_site(self):
        source = register_source('https://publisher.org.br/act', role='gazette',
            config={'document': {'isolated': True}})
        body = ('O Centro Federal de Educação Tecnológica de Estado Exemplo (CFET-AA), torna público '
                'concurso para Contador. PÁGINA OFICIAL: www.cfetaa.org.br').encode()
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'], {'url': source['url'], 'institution': 'Ministério da Educação'})
        self.assertEqual(document['source_authorities'][0]['url'], 'https://www.cfetaa.org.br')

    def test_issuer_identity_comes_from_the_selected_act_page(self):
        source = register_source('https://publisher.org.br/edition.pdf', role='gazette',
            config={'document': {'isolated': True, 'page_field': 'page'}})
        pages = [{'page': 1, 'text': 'O Tribunal Regional de Estado Outro torna público um aviso.'},
                 {'page': 2, 'text': 'O Centro Federal de Educação de Estado Exemplo (CFET-AA), torna público concurso.'}]
        context = {'url': source['url'], 'institution': 'Diário Oficial', 'page': 2}
        with patch('backend.collectors.documents.fetch', return_value=b'%PDF-1.7'), \
                patch('backend.collectors.documents.extract_pdf', return_value=('extracted', pages)):
            read_document(source['id'], source['url'], context)
        self.assertEqual(context['institution'], 'Centro Federal de Educação de Estado Exemplo (CFET-AA)')

    def test_document_navigation_preserves_archive_paths_for_all_roles(self):
        from backend.collectors.documents import discovered_links
        source = register_source('https://publisher.org.br/', role='institution')
        links = [('https://publisher.org.br/2024/', '2024'),
                 ('https://publisher.org.br/archive/', 'Anteriores'),
                 ('https://publisher.org.br/contact/', 'Contato')]
        _, _, related = discovered_links(source['id'], source['url'], links)
        self.assertEqual([item['label'] for item in related], ['2024', 'Anteriores'])

    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory.name});env.start();self.addCleanup(env.stop)
        self.source=register_source('https://publisher.org.br/acts/1',adapter='html',role='gazette',
            config={'document':{'text_path':'data.content','isolated':True,'html_class':'user-act'}})

    def test_navigation_prioritizes_current_publications_before_old_notice_matches(self):
        current = {'url': 'https://publisher.org/concurso-2024', 'label': 'Concurso de servidores 2024'}
        old = {'url': 'https://publisher.org/EditaldeAberturaConcurso2011.pdf', 'label': 'Edital de abertura'}
        self.assertGreater(publication_link_rank(current, ['edital', 'concurso']),
                           publication_link_rank(old, ['edital', 'concurso']))
        unrelated = {'url': 'https://publisher.org/2024/contato', 'label': 'Contato'}
        self.assertGreater(publication_link_rank(current, ['concurso']), publication_link_rank(unrelated, ['concurso']))

    def test_json_act_uses_declared_content_field(self):
        body=json.dumps({'data':{'content':'<h1>EDITAL 01/2026</h1><p>Concurso público</p>'}}).encode()
        with patch('backend.collectors.documents.fetch',return_value=body):
            document=read_document(self.source['id'],self.source['url'])
        self.assertEqual(document['media_type'],'application/json')
        self.assertEqual(document['kind'],'gazette_act')
        self.assertTrue(document['act_isolated'])
        self.assertIn('Concurso público',document['pages'][0]['text'])

    def test_json_missing_or_non_text_body_fails_explicitly(self):
        for payload in ({'data':{}},{'data':{'content':[]}},{'data':{'content':''}}):
            with self.subTest(payload=payload),patch('backend.collectors.documents.fetch',return_value=json.dumps(payload).encode()),self.assertRaises(ValueError):
                read_document(self.source['id'],self.source['url'])

    def test_html_scope_excludes_navigation_and_footer(self):
        body=b'<nav>False deadline 2099</nav><div class="user-act"><h1>Official act</h1><p>Concurso publico</p></div><footer>False role</footer>'
        with patch('backend.collectors.documents.fetch',return_value=body):
            document=read_document(self.source['id'],self.source['url'])
        self.assertNotIn('False',document['pages'][0]['text'])
        self.assertIn('Concurso',document['pages'][0]['text'])

    def test_missing_configured_scope_is_not_silently_full_page(self):
        with patch('backend.collectors.documents.fetch',return_value=b'<main>Different layout</main>'),self.assertRaises(ValueError):
            read_document(self.source['id'],self.source['url'])

    def test_ordinary_html_does_not_claim_isolated_act_boundaries(self):
        source=register_source('https://other-publisher.org.br/act')
        with patch('backend.collectors.documents.fetch',return_value=b'<main>Concurso publico</main>'):
            document=read_document(source['id'],source['url'])
        self.assertNotIn('act_isolated',document)

    def test_isolated_act_provenance_propagates_to_observed_documents(self):
        source=register_source('https://publisher.org.br/act',role='gazette',config={'document':{'isolated':True}})
        bodies={source['url']:b'<h1>Concurso</h1><a href="/edital.pdf">Edital</a>','https://publisher.org.br/edital.pdf':b'%PDF-fixture'}
        with patch('backend.collectors.documents.fetch',side_effect=lambda url,**kwargs:bodies[url]),patch('backend.collectors.documents.extract_pdf',return_value=('extracted',[{'page':1,'text':'Concurso publico'}])):
            result=enrich_observation(source['id'],{'url':source['url'],'title':'Concurso','source_definition':source,'research_context':source['research_context']})
        self.assertTrue(result['diary_origin']['act_isolated'])
        self.assertEqual(result['documents'][0]['relationship'],'source_act')
        self.assertEqual(result['documents'][1]['relationship'],'observed_link')

    def test_literal_external_organizer_link_is_followed_with_provenance(self):
        source=register_source('https://publisher.org.br/act',role='gazette',config={'document':{'isolated':True}})
        link='https://new-organizer.org.br/concursos/1'
        bodies={source['url']:f'<article>Concurso público <a href="{link}">Organizadora</a></article>'.encode(),link:b'<p>Official organizer content</p>'}
        with patch('backend.collectors.documents.fetch',side_effect=lambda url,**kwargs:bodies[url]):
            result=enrich_observation(source['id'],{'url':source['url'],'source_definition':source})
        self.assertEqual(len(result['documents']),2)
        self.assertEqual(result['bank_discoveries'][0]['discovered_from'],source['url'])

    def test_external_organizer_uses_generic_html_not_publisher_content_scope(self):
        link='https://new-organizer.org.br/concursos/1'
        bodies={self.source['url']:f'<div class="user-act">Concurso público <a href="{link}">Organizadora</a></div>'.encode(),link:b'<main>Organizer details</main>'}
        with patch('backend.collectors.documents.fetch',side_effect=lambda url,**kwargs:bodies[url]):
            result=enrich_observation(self.source['id'],{'url':self.source['url'],'source_definition':self.source})
        self.assertEqual(len(result['documents']),2)
        self.assertEqual(result['document_errors'],[])
        self.assertNotIn('act_isolated',result['documents'][1])

    def test_scanned_configured_act_never_claims_isolated_text(self):
        with patch('backend.collectors.documents.fetch',return_value=b'%PDF-scan'),patch('backend.collectors.documents.extract_pdf',return_value=('needs_ocr',[])):
            document=read_document(self.source['id'],self.source['url'])
        self.assertEqual(document['status'],'needs_ocr')
        self.assertEqual(document['media_type'],'application/pdf')
        self.assertNotIn('act_isolated',document)
