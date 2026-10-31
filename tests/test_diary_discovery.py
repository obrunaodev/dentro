import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from backend.collectors.banks import document_kind, publication_kind
from backend.collectors.documents import discovered_links, enrich_observation, permitted_url, read_document
from backend.collectors.sources import SafeRedirect, collect
from backend.collectors.lead_pipeline import enrich_gazette_leads
from backend.collectors.protocols import parse_json
from tests.collector_config import register_source
from backend.collectors.pending import drain_pending
from backend.collectors.text_links import public_content_url, text_links


class DiaryDiscoveryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.source=register_source('https://www.mg.gov.br/',allowed_hosts=['www.mg.gov.br','www.emater.mg.gov.br','www.jornalminasgerais.mg.gov.br'])['id']
        self.act_source=register_source('https://www.in.gov.br/',role='gazette',config={'document':{'html_class':'texto-dou','isolated':True}})['id']

    def test_wrapped_mg_urls_recover_only_literal_host_and_preserve_text(self):
        text = ('nos endereços eletrônicos www  .emater .mg .gov .br e www  .\n'
                'gestaodeconcursos .com .br .')
        links = text_links(text)
        self.assertEqual([item['url'] for item in links],
                         ['https://www.emater.mg.gov.br', 'https://www.gestaodeconcursos.com.br'])
        self.assertIn('\n', links[1]['literal'])
        self.assertTrue(links[1]['reconstructed'])
        http = text_links('http://www.cebraspe.org.br/concursos/drei_26_exame_aptidao,')[0]
        self.assertEqual(http['url'], 'http://www.cebraspe.org.br/concursos/drei_26_exame_aptidao')
        self.assertTrue(http['literal'].startswith('http://'))

    def test_dou_extracts_only_authoritative_article_and_plaintext_links(self):
        url = 'https://www.in.gov.br/web/dou/-/edital-n-34/2026-740963823'
        html = ('<nav>Inscrições até 01/01/2099 <a href="https://evil.test/edital.pdf">Edital falso</a></nav>'
                '<div class="texto-dou"><p>EDITAL Nº 34/2026</p><p>Concurso público</p>'
                '<p>http://www.cebraspe.org.br/concursos/drei_26_exame_aptidao</p></div>'
                '<footer>Técnico de Informática Minas Gerais</footer>').encode()
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.act_source, url)
        self.assertEqual(document['kind'], 'gazette_act')
        self.assertTrue(document['act_isolated'])
        self.assertNotIn('2099', document['pages'][0]['text'])
        self.assertNotIn('Informática', document['pages'][0]['text'])
        self.assertEqual(document['bank_links'][0]['url'], 'https://www.cebraspe.org.br/concursos/drei_26_exame_aptidao')
        self.assertEqual(document['literal_links'][0]['literal'], 'http://www.cebraspe.org.br/concursos/drei_26_exame_aptidao')

    def test_missing_dou_article_body_does_not_become_full_official_document(self):
        with patch('backend.collectors.documents.fetch', return_value=b'<nav>Concurso publico</nav>'):
            with self.assertRaisesRegex(ValueError, 'Configured document body'):
                read_document(self.act_source, 'https://www.in.gov.br/web/dou/-/edital-123')

    def test_unlabeled_navigation_icons_are_not_treated_as_organizers(self):
        html = b'<a href="https://intranet.publisher.org.br/"><img src="intranet.svg"></a><a href="https://social.org.br/profile"><img src="social.svg"></a><a href="/concurso-2026">Concurso publico 2026</a>'
        source = register_source('https://publisher.org.br/concursos')['id']
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(source, 'https://publisher.org.br/concursos')
        self.assertEqual(document['bank_links'], [])
        self.assertEqual([page['url'] for page in document['related_pages']], ['https://publisher.org.br/concurso-2026'])

    def test_literal_organizer_homepage_in_official_act_text_remains_discoverable(self):
        html = b'<div class="texto-dou"><p>EDITAL Concurso publico. Organizadora: https://organizer.org.br/</p></div>'
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.act_source, 'https://www.in.gov.br/web/dou/-/edital-123')
        self.assertEqual([link['url'] for link in document['bank_links']], ['https://organizer.org.br/'])

    def test_actual_collection_prioritizes_notice_pages_over_generic_navigation(self):
        source = register_source('https://publisher.org.br/listing', config={'include_terms': ['concurso', 'edital']})['id']
        pages = {'https://publisher.org.br/listing': b'<a href="/concursos">Concursos</a><a href="/concurso-2026">Edital de concurso publico 2026</a>',
                 'https://publisher.org.br/concursos': b'<h1>Generic navigation</h1>',
                 'https://publisher.org.br/concurso-2026': b'<a href="/opening-2026.pdf">Edital de abertura</a>',
                 'https://publisher.org.br/opening-2026.pdf': (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()}
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: pages[url]) as network:
            document = enrich_observation(source, {'url': 'https://publisher.org.br/listing'})
        self.assertEqual(network.call_args_list[1].args[0], 'https://publisher.org.br/concurso-2026')
        self.assertTrue(any(item['url'].endswith('/opening-2026.pdf') and item['status'] == 'extracted'
                            for item in document['documents']))

    def test_observed_official_institution_links_are_followed_without_hardcoded_seeds(self):
        url = 'https://www.in.gov.br/web/dou/-/edital-123'
        links = [('http://concursos.ifmg.edu.br/concursos/1077', ''),
                 ('https://www.hemominas.mg.gov.br/trabalhe/concursos-publicos', 'Concurso'),
                 ('https://fake.gov.br.evil.test/edital', 'Concurso')]
        documents, banks, related = discovered_links(self.act_source, url, links)
        self.assertEqual([item['url'] for item in related],
                         ['https://concursos.ifmg.edu.br/concursos/1077', 'https://www.hemominas.mg.gov.br/trabalhe/concursos-publicos'])
        self.assertEqual(documents, [])
        self.assertEqual(len(banks),2)
        for host in ('127.0.0.1', 'gov.br.evil.test', 'evilgov.br', 'gov.br'):
            self.assertFalse(permitted_url(self.source,'https://'+host+'/'))

    def test_private_candidate_workflows_are_not_crawl_targets(self):
        for url in ('https://www.cebraspe.org.br/login',
                    'https://www.mg.gov.br/concursos?cpf=123',
                    'https://fundep.selecao.net.br/area-do-candidato',
                    'https://www.institutoaocp.org.br/inscricao/1'):
            self.assertIsNone(public_content_url(url))
        self.assertIsNotNone(public_content_url('https://www.mg.gov.br/edital-abertura-inscricoes.pdf'))

    def test_public_official_bulletins_are_not_confused_with_personal_score_reports(self):
        for path in ('boletim-oficial', 'boletim-oficial/2026', 'boletim_oficial/edicoes'):
            self.assertIsNotNone(public_content_url('https://publisher.org.br/' + path))
        for path in ('boletim', 'boletim-individual/123', 'boletim-desempenho/123'):
            self.assertIsNone(public_content_url('https://publisher.org.br/' + path))

    def test_bank_landing_page_matches_the_same_card_not_adjacent_contests(self):
        root = 'https://www.gestaodeconcursos.com.br'
        emater = 'https://fundep.selecao.net.br/informacoes/71/'
        other = 'https://fundep.selecao.net.br/informacoes/58/'
        html = ('<div><div><div>EMATER – Empresa de Assistência Técnica e Extensão Rural do Estado de Minas Gerais</div>'
                '<div>CONCURSO PÚBLICO DA EMATER-MG - EDITAL Nº 01/2026</div>'
                f'<div><a href="{emater}">Saiba Mais</a></div></div>'
                '<div><div>SOCIEDADE BRASILEIRA DE PNEUMOLOGIA E TISIOLOGIA - SBPT</div>'
                f'<div><a href="{other}">Saiba Mais</a></div></div></div>').encode()
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.source, root, context={'title': 'EMATER-MG – Edital 01/2026', 'institution': 'EMATER'},
                                     discovered_from='https://www.emater.mg.gov.br/concurso')
        self.assertEqual([item['url'] for item in document['related_pages']], [emater])
        self.assertIn('EMATER', document['related_pages'][0]['label'])

    def test_fundep_declared_latin_charset_retains_amendments_and_opaque_annexes(self):
        url = 'https://fundep.selecao.net.br/informacoes/71/'
        base = 'https://anexos-r2.selecao.net.br/uploads/590/concursos/71/anexos/'
        html = ('<meta charset="iso-8859-1"><h1>Concurso EMATER</h1>'
                f'<a href="{base}abc.pdf">RETIFICAÇÃO II EDITAL - 10/09/2026</a>'
                f'<a href="{base}def.pdf">ANEXO II - Empregos públicos e locais das vagas</a>'
                f'<a href="{base}ghi.pdf">Edital nº 01/2026 - EMATER 2026 - DIVULGADO EM 29/07/2026</a>').encode('latin1')
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.source, url, discovered_from='https://www.emater.mg.gov.br/concurso')
        self.assertEqual([item['kind'] for item in document['linked_documents']], ['amendment', 'edital', 'edital'])
        self.assertFalse(document['decoding_warning'])
        self.assertTrue(permitted_url(self.source, base + 'abc.pdf', discovered_from=url))
        self.assertFalse(permitted_url(self.source, base + 'abc.pdf'))

    def test_cms_download_without_pdf_suffix_is_archived_and_extracted(self):
        parent = 'https://www.mg.gov.br/planejamento/documento/edital-hemominas'
        download = 'https://www.hemominas.mg.gov.br/pasta-midia/arquivo/73/download'
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        html = f'<div><h1>Edital HEMOMINAS nº01/2024</h1><a href="{download}">Baixar</a></div>'.encode()
        with patch('backend.collectors.documents.fetch', side_effect=[html, pdf]):
            result = enrich_observation(self.source, {'url': parent})
        self.assertEqual(result['document_errors'], [])
        self.assertEqual(result['documents'][-1]['url'], download)
        self.assertEqual(result['documents'][-1]['media_type'], 'application/pdf')
        self.assertEqual(len(result['documents'][-1]['pages']), 2)

    def test_publication_kind_separates_base_from_later_act(self):
        self.assertEqual(publication_kind([{'text': 'CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS\n1. DISPOSIÇÕES PRELIMINARES'}]), 'opening')
        self.assertEqual(publication_kind([{'text': 'EDITAL Nº7\nRESULTADO FINAL DO CONCURSO PÚBLICO'}]), 'later_act')
        self.assertEqual(publication_kind([{'text': 'Cargos e vagas'}], 'ANEXO II – Quadro de cargos'), 'annex')
        self.assertEqual(document_kind('https://fundep.selecao.net.br/file/123', 'Edital nº01/2026 - DIVULGADO EM 29/07/2026'), 'edital')
        self.assertIsNone(document_kind('https://fundep.selecao.net.br/file/123', 'Edital N.9/2024 - Nome de Pessoa'))

    def test_only_registered_bank_alias_redirects_keep_https_and_auth_is_not_forwarded(self):
        handler = SafeRedirect()
        request = Request('https://www.selecon.org.br')
        redirected = handler.redirect_request(request, None, 301, 'Moved', {}, 'https://selecon.org.br/')
        self.assertEqual(redirected.full_url, 'https://selecon.org.br/')
        for target in ('https://evil.test/', 'http://selecon.org.br/'):
            with self.assertRaises(ValueError):
                handler.redirect_request(request, None, 301, 'Moved', {}, target)
        request.add_header('Authorization', 'Bearer example')
        with self.assertRaises(ValueError):
            handler.redirect_request(request, None, 301, 'Moved', {}, 'https://selecon.org.br/')

    def test_new_discovery_does_not_shift_the_saved_pdf_tail(self):
        parent = 'https://www.mg.gov.br/concurso/2026'
        continuation = parent + '/comunicados'
        inventory = [{'url': f'https://www.mg.gov.br/prova-ti-{index}.pdf', 'label': 'Prova TI',
                      'kind': 'exam', 'discovered_from': parent} for index in range(9)]
        new = 'https://www.mg.gov.br/edital-abertura.pdf'
        cursor = {'pending': [continuation], 'visited': [parent], 'inventory': inventory, 'banks': []}
        html = f'<p>Concurso</p><a href="{new}">Edital de Abertura</a>'.encode()
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: html if url == continuation else pdf):
            result = enrich_observation(self.source, {'url': parent}, linked_document_offset=8, discovery_cursor=cursor)
        self.assertEqual([item['url'] for item in result['document_inventory']],
                         [item['url'] for item in inventory] + [new])
        self.assertEqual([item['url'] for item in result['documents']], [continuation, inventory[-1]['url'], new])
        self.assertEqual(result['linked_document_batch']['next_offset'], 0)

    def test_storage_pdf_is_discovered_from_official_link_but_not_storage_html(self):
        pdf = 'https://s3.sa-east-1.amazonaws.com/cdn.concursos.ifmg.edu.br/edital/1/48/69a6a9028b444c4fbbf7ed36d9f41dff.pdf'
        source=register_source('https://concursos.ifmg.edu.br/concursos')['id']
        documents, banks, related = discovered_links(source,'https://concursos.ifmg.edu.br/concursos',[(pdf,'')])
        self.assertEqual([item['url'] for item in documents], [pdf])
        self.assertFalse(permitted_url(self.act_source,pdf))
        self.assertTrue(permitted_url(self.act_source,pdf,'https://concursos.ifmg.edu.br/concursos'))
        self.assertFalse(permitted_url(self.act_source, 'https://s3.sa-east-1.amazonaws.com/admin'))

    def test_unregistered_public_bank_pdf_is_discovered_from_the_official_page(self):
        html = b'<main>Concurso <a href="https://unseen-bank.org.br/edital.pdf">Edital</a><a href="https://[bad/">Malformed</a></main>'
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.source, 'https://www.mg.gov.br/concurso')
        self.assertEqual(document['discovery_gaps'], [])
        self.assertEqual(document['linked_documents'], [{'url': 'https://unseen-bank.org.br/edital.pdf',
                         'label': 'Edital', 'kind': 'edital', 'discovered_from': 'https://www.mg.gov.br/concurso'}])

    def test_actual_mg_act_seeds_bank_discovery_with_full_original_provenance(self):
        fixture = Path(__file__).parent / 'fixtures/collectors/gazette_acts/mg_emater_2026_10_24.json'
        parent = json.loads(fixture.read_text())['observation']
        parent['research_context']={'role_terms':['Informática','Tecnologia da Informação']}
        parent['source_definition']={'role':'gazette','allowed_hosts':['www.jornalminasgerais.mg.gov.br'],'config':{'act_boundary':{'ignore_pattern':r'(?i)^minas gerais.*diário|^Documento assinado|^A autenticidade deste documento','end_pattern':r'^\s*(?:(?:\d+(?:[,.]\d+)?)\s+cm\s*-\s*)?\d{1,2}\s+(?P<id>\d{6,9})\s*-\s*\d+\s*$'}}}
        root = 'https://www.gestaodeconcursos.com.br'
        contest = 'https://fundep.selecao.net.br/informacoes/71/'
        pdf_url = 'https://anexos-r2.selecao.net.br/uploads/590/concursos/71/anexos/7f2b78b6-e84c-406f-bbee-2d4962e9c979.pdf'
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        bank = f'<div>CONCURSO PÚBLICO DA EMATER-MG - EDITAL Nº01/2026 <a href="{contest}">Saiba Mais</a></div>'.encode()
        detail = f'<h1>EMATER-MG</h1><a href="{pdf_url}">Edital nº01/2026 - DIVULGADO EM 29/07/2026</a>'.encode()
        bodies = {root: bank, contest: detail, pdf_url: pdf, 'https://www.emater.mg.gov.br': b'<h1>EMATER</h1>'}
        result = {'observations': [parent], 'sweep_complete': True}
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: bodies[url]):
            enrich_gazette_leads(self.source, result, 3)
        child = result['observations'][1]
        self.assertTrue(child['documents'][0]['act_isolated'])
        self.assertEqual(child['documents'][0]['act_url'], child['url'])
        self.assertEqual(child['documents'][0]['edition_sha256'], parent['documents'][0]['sha256'])
        self.assertNotEqual(child['documents'][0]['act_sha256'], child['documents'][0]['edition_sha256'])
        linked = next(doc for doc in child['documents'] if doc['url'] == pdf_url)
        self.assertEqual(linked['discovery_origin']['act_url'], child['url'])
        self.assertEqual(linked['relationship'], 'unassociated')
        self.assertEqual(linked['notice_association']['status'], 'unconfirmed_notice')
        self.assertEqual(child['document_errors'], [])

    def test_generic_tree_manifest_keeps_every_observed_act(self):
        body=(Path(__file__).parent/'fixtures/collectors/gazette_acts/bh_manifest_7794.json').read_bytes()
        definition=register_source('https://publisher.org.br/edition/1/summary',adapter='json',role='gazette',
            config={'items_path':'data','children_path':'filhos','filters':{'tipo':['A']},'fields':{'title':'descricao','institution':'orgao.nome_orgao'},'url_template':'https://publisher.org.br/act/{id}'})
        rows,_=parse_json(body,definition,definition['url'])
        self.assertEqual(len(rows),107)
        self.assertEqual(len({row['url'] for row in rows}),107)
        self.assertTrue(any(row['url'].endswith('/493062') for row in rows))

    def test_mg_child_queue_resumes_bank_without_requesting_the_journal_again(self):
        parent = 'https://www.jornalminasgerais.mg.gov.br/edicao-do-dia?dados=original'
        child = {'url': parent + '#ato-2273161', 'parent_url': parent,
                 'title': 'EMATER-MG Edital01/2026', 'institution': 'EMATER-MG',
                 'journal_id': 331265, 'page': 29}
        bank = 'https://fundep.selecao.net.br/informacoes/71/'
        cursor = {'pending': [bank], 'visited': [child['url']], 'inventory': [], 'banks': [],
                  'origins': {bank: child['url']}}
        result = {'observations': [], 'status': 'partial', 'sweep_complete': True}
        with patch('backend.collectors.documents.fetch', return_value=b'<h1>EMATER Concurso Publico</h1>') as bank_fetch, patch('backend.collectors.sources.fetch') as journal_fetch:
            drain_pending(self.source, result, [child], {}, {}, {child['url']: cursor}, 3, 0)
        journal_fetch.assert_not_called()
        self.assertEqual([call.args[0] for call in bank_fetch.call_args_list], [bank])
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)

    def test_mg_full_edition_recovers_cross_page_act_without_mixing_other_pages(self):
        fixture = Path(__file__).parent / 'fixtures/collectors/gazette_acts/mg_hemominas_2024_11_26.json'
        parent = json.loads(fixture.read_text())['observation']
        parent['research_context']={'role_terms':['Informática','Tecnologia da Informação']}
        parent['source_definition']={'role':'gazette','allowed_hosts':['www.jornalminasgerais.mg.gov.br'],'config':{'act_boundary':{'ignore_pattern':r'(?i)^minas gerais.*diário|^Documento assinado|^A autenticidade deste documento','end_pattern':r'^\s*(?:(?:\d+(?:[,.]\d+)?)\s+cm\s*-\s*)?\d{1,2}\s+(?P<id>\d{6,9})\s*-\s*\d+\s*$'}}}
        parent['page'] = 65
        document = parent['documents'][0]
        document['_edition_pages'] = document['pages']
        document['pages'] = [page for page in document['pages'] if page['page'] == 65]
        result = {'observations': [parent], 'sweep_complete': True}
        enrich_gazette_leads(self.source, result, 0)
        child = result['observations'][1]
        self.assertTrue(child['documents'][0]['act_isolated'])
        self.assertEqual(child['pages'], list(range(61, 71)))
        self.assertEqual([page['page'] for page in parent['documents'][0]['pages']], [65])
        self.assertNotIn('_edition_pages', parent['documents'][0])
        self.assertTrue(any('Informática' in page['text'] for page in child['documents'][0]['pages']))

    def test_generic_manifest_document_sweeps_advance_past_completed_first_children(self):
        definition=register_source('https://publisher.org.br/summary',adapter='json',role='gazette',
            config={'items_path':'items','fields':{'title':'title','url':'url'},'document':{'text_path':'content','isolated':True}})
        listing=json.dumps({'items':[{'title':f'Official act {i}','url':f'/act/{i}'} for i in range(7)]}).encode()
        requested=[]
        def download(url,**kwargs):
            requested.append(url)
            return json.dumps({'content':'Official source body'}).encode()
        with patch('backend.collectors.sources.fetch',return_value=listing) as fetch,patch('backend.collectors.documents.fetch',side_effect=download):
            first=collect(definition['id'],document_limit=3)
            second=collect(definition['id'],document_limit=3,document_offset=first['document_batch']['next_offset'],search_cursor=first['search_batch']['next_cursor'])
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(len(set(requested)),6)
        self.assertEqual(second['document_batch']['next_offset'],6)

    def test_duplicate_manifest_rows_do_not_double_count_acts(self):
        definition=register_source('https://publisher.org.br/summary',adapter='json',
            config={'items_path':'items','fields':{'title':'title','url':'url'}})
        listing=json.dumps({'items':[{'title':'One','url':'/act/1'},{'title':'One repeated','url':'/act/1'}]}).encode()
        with patch('backend.collectors.sources.fetch',return_value=listing):
            result=collect(definition['id'],document_limit=0)
        self.assertEqual(len(result['observations']),1)


if __name__ == '__main__':
    unittest.main()
