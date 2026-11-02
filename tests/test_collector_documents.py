import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch
from urllib.error import HTTPError

from tests.collector_config import register_source
from backend.collectors.registry import register_history_target, target

from backend.collectors.banks import bank_link, document_kind
from backend.collectors.history import collect_history, history_candidates
from backend.collectors.documents import candidate_evidence as extract_evidence, compare_versions, enrich_observation, permitted_url, read_document
from backend.collectors.sources import LIMIT, PDF_LIMIT, collect, enrich_batch, fetch


def candidate_evidence(pages):
    return extract_evidence(pages,['Analista','Técnico','Tecnologia da Informação','TI'])


class DocumentCollectionTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': self.directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.url = 'https://prefeitura.pbh.gov.br/prodabel/oportunidades-de-trabalho/concurso-publico-1-2024'
        self.definition = register_source(self.url, allowed_hosts=['prefeitura.pbh.gov.br','www.gov.br','www.in.gov.br','www.mg.gov.br','alfa.edu.br','beta.edu.br'])
        self.source=self.definition['id']

    def test_official_description_yields_literal_review_evidence(self):
        # Text from the official PRODABEL 1/2024 listing; markup is abbreviated.
        body = ('<html><body><h1>PRODABEL - Edital Nº 1/2024 - Concurso Público</h1>'
                '<p>Analista de Tecnologia da Informação - TIC</p>'
                '<p>PERÍODO DA INSCRIÇÃO: 07/05/2024 até 06/06/2024</p>'
                '<script>falso concurso público</script>'
                '<a href="/sites/default/files/edital.pdf">Edital</a>'
                '<a href="/resultado-preliminar-dos-pedidos-de-isencao-deferidos.pdf">resultado</a>'
                '<a href="/edital-preliminar-de-inscricoes-homologadas.pdf">inscrições</a>'
                '<a href="https://other.example/edital.pdf">externo</a></body></html>').encode()
        with patch('backend.collectors.documents.fetch', return_value=body):
            result = read_document(self.source, self.url)
        self.assertEqual(result['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual((Path(self.directory.name) / result['archive_key']).read_bytes(), body)
        self.assertTrue(any(e['kind'] == 'role' and 'Analista de Tecnologia da Informação - TIC' in e['passage'] for e in result['evidence']))
        self.assertTrue(any(e['kind'] == 'dates' and '07/05/2024' in e['passage'] for e in result['evidence']))
        self.assertFalse(any('falso' in e['passage'] for e in result['evidence']))
        self.assertEqual(result['links'], ['https://prefeitura.pbh.gov.br/sites/default/files/edital.pdf'])

    def test_amendment_preserves_page_and_passage_without_changing_deadline(self):
        pages = [{'page': 2, 'text': 'RETIFICAÇÃO DO EDITAL\nInscrições até 17/11/2026'}]
        evidence = candidate_evidence(pages)
        self.assertEqual(evidence[0], {'kind': 'amendment', 'page': 2, 'passage': 'RETIFICAÇÃO DO EDITAL'})
        self.assertEqual(evidence[1]['passage'], 'RETIFICAÇÃO DO EDITAL\nInscrições até 17/11/2026')
        self.assertNotIn('deadline', evidence[1])

    def test_repetitive_selection_language_does_not_hide_later_role_evidence(self):
        pages = [{'page': 1, 'text': '\n'.join(['Concurso Público'] * 100)},
                 {'page': 2, 'text': 'Analista de Tecnologia da Informação'}]
        evidence = candidate_evidence(pages)
        self.assertEqual(sum(item['kind'] == 'selection' for item in evidence), 15)
        self.assertTrue(any(item['kind'] == 'role' and item['page'] == 2 for item in evidence))

    def test_same_document_is_idempotent_and_change_does_not_delete_prior_version(self):
        first = b'<p>Concurso publico</p>'
        second = b'<p>Concurso publico retificado</p>'
        with patch('backend.collectors.documents.fetch', side_effect=[first, first, second]):
            a, same, changed = (read_document(self.source, self.url) for _ in range(3))
        self.assertEqual(a['archive_key'], same['archive_key'])
        self.assertEqual(compare_versions([a], [same]), [])
        self.assertEqual(compare_versions([a], [changed])[0]['change'], 'changed')
        self.assertEqual(compare_versions([a], []), [])
        self.assertEqual((Path(self.directory.name) / a['archive_key']).read_bytes(), first)
        self.assertEqual((Path(self.directory.name) / changed['archive_key']).read_bytes(), second)

    def test_pdf_error_does_not_erase_parent_document(self):
        html = b'<p>Concurso publico</p><a href="/edital.pdf">Edital</a>'
        pdf_url = 'https://prefeitura.pbh.gov.br/edital.pdf'
        error = HTTPError(pdf_url, 403, 'Forbidden', {}, None)
        with patch('backend.collectors.documents.fetch', side_effect=[html, error]):
            result = enrich_observation(self.source, {'url': self.url})
        self.assertEqual(len(result['documents']), 1)
        self.assertEqual(result['document_errors'], [{'url': pdf_url, 'error': 'HTTP 403'}])

    def test_allowlist_rejects_credentials_insecure_and_other_hosts(self):
        for url in ('http://prefeitura.pbh.gov.br/a', 'https://evil.example/a',
                    'https://name@prefeitura.pbh.gov.br/a', 'https://prefeitura.pbh.gov.br:8443/a'):
            self.assertFalse(permitted_url(self.source, url))
        self.assertTrue(permitted_url(self.source, self.url))

    def test_document_batch_cycles_all_current_candidates_without_repeating_in_one_run(self):
        observations = [{'url': f'https://prefeitura.pbh.gov.br/concurso-{i}'} for i in range(5)]
        with patch('backend.collectors.documents.enrich_observation', side_effect=lambda source, item: {**item, 'documents': []}) as enrich:
            first = enrich_batch(self.source, observations, 0, 3)
            second = enrich_batch(self.source, observations, first['next_offset'], 3)
        self.assertEqual(first, {'offset': 0, 'processed': 3, 'total_candidates': 5, 'deferred': 0, 'next_offset': 3})
        self.assertEqual(second, {'offset': 3, 'processed': 2, 'total_candidates': 5, 'deferred': 0, 'next_offset': 0})
        urls = [call.args[1]['url'] for call in enrich.call_args_list]
        self.assertEqual([url.rsplit('-', 1)[-1] for url in urls], ['0', '1', '2', '3', '4'])

    def test_seplag_and_mgi_documents_are_eligible_but_workbook_is_not_reprocessed(self):
        with patch('backend.collectors.documents.enrich_observation', side_effect=lambda source, item: {**item, 'documents': []}) as enrich:
            rows = [{'url': 'https://www.gov.br/gestao/tabela.xlsx'},
                    {'url': 'https://www.in.gov.br/web/dou/-/portaria-123'}]
            mgi = enrich_batch(self.source, rows, 0, 3)
            seplag = enrich_batch(self.source, [{'url': 'https://www.mg.gov.br/planejamento/busca-documentos'}], 0, 3)
        self.assertEqual(mgi['total_candidates'], 1)
        self.assertNotIn('documents', rows[0])
        self.assertIn('documents', rows[1])
        self.assertEqual(seplag['processed'], 1)
        self.assertEqual(enrich.call_count, 2)

    def test_invalid_document_batch_does_not_start_fetch(self):
        with patch('backend.collectors.sources.fetch') as download:
            for arguments in ({'document_offset': -1}, {'document_limit': 11}, {'document_offset': True}):
                with self.assertRaises(ValueError):
                    collect('dou', **arguments)
        download.assert_not_called()

    def test_pdf_uses_larger_limit_without_raising_page_limit(self):
        with patch('backend.collectors.documents.fetch', return_value=b'<p>concurso</p>') as download:
            read_document(self.source, self.url)
            download.assert_called_once_with(self.url, timeout=10, limit=LIMIT)
        with patch('backend.collectors.documents.fetch', return_value=b'%PDF-1.4\n') as download, patch('backend.collectors.documents.extract_pdf', return_value=('needs_ocr', [])):
            pdf_url = 'https://prefeitura.pbh.gov.br/edital.pdf'
            read_document(self.source, pdf_url)
            download.assert_called_once_with(pdf_url, timeout=10, limit=PDF_LIMIT)

    def test_both_download_limits_are_enforced(self):
        class Response:
            status = 200
            headers = {}
            def __init__(self, size):
                self.size = size

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return 'https://prefeitura.pbh.gov.br/edital.pdf'

            def read(self, count):
                return b'x' * min(self.size, count)

        class Opener:
            def __init__(self, size):
                self.size = size

            def open(self, request, timeout):
                return Response(self.size)

        url = 'https://prefeitura.pbh.gov.br/edital.pdf'
        with patch('backend.collectors.sources.build_opener', return_value=Opener(LIMIT + 1)):
            with self.assertRaisesRegex(ValueError, 'download limit'):
                fetch(url)
            self.assertEqual(len(fetch(url, limit=PDF_LIMIT)), LIMIT + 1)
        with patch('backend.collectors.sources.build_opener', return_value=Opener(PDF_LIMIT + 1)):
            with self.assertRaisesRegex(ValueError, 'download limit'):
                fetch(url, limit=PDF_LIMIT)
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            fetch(url, limit=PDF_LIMIT + 1)

    def test_scanned_pdf_remains_needs_ocr_and_page_is_retained(self):
        pdf = b'%PDF-1.4\nexample'
        with patch('backend.collectors.documents.fetch', return_value=pdf), patch('backend.collectors.documents.extract_pdf', return_value=('needs_ocr', [])):
            result = read_document(self.source, 'https://prefeitura.pbh.gov.br/edital.pdf')
        self.assertEqual(result['status'], 'needs_ocr')
        self.assertEqual(result['evidence'], [])
        self.assertEqual((Path(self.directory.name) / result['archive_key']).read_bytes(), pdf)

    def historical_source(self):
        return register_history_target(target(self.source), {'states': [], 'search_terms': [], 'role_terms': []})

    def test_numeric_bank_pdf_uses_anchor_title_and_preserves_provenance(self):
        source = self.historical_source()
        bank = 'https://www.institutoconsulplan.org.br/getConc.aspx?key=LIOKd18Pi/Y='
        pdf = 'https://cdnsite.institutoconsulplan.org.br/concursos/1210/50_173749.pdf'
        bodies = {self.url: f'<p>Concurso Público</p><a href="{bank}">Banca organizadora</a>'.encode(),
                  bank: f'<h1>PRODABEL</h1><a href="{pdf}">Gabaritos Oficiais Definitivos (pós-recurso)</a>'.encode(),
                  pdf: b'%PDF-1.4\nexample'}
        pages = [{'page': 3, 'text': 'GABARITO OFICIAL DEFINITIVO\nAnalista de Tecnologia da Informação\n01 A 02 B'}]
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: bodies[url]), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', pages)):
            result = enrich_observation(source, {'url': self.url, 'source_definition': self.definition})
        key = result['documents'][-1]
        self.assertEqual(key['kind'], 'answer_key')
        self.assertEqual(key['discovered_from'], bank)
        self.assertEqual(key['pages'], pages)
        self.assertEqual(result['bank_discoveries'][0]['discovered_from'], self.url)
        self.assertEqual(result['document_errors'], [])

    def test_private_bank_endpoints_and_lookalike_domains_are_not_followed(self):
        html = (b'<p>Concurso publico</p><a href="https://www.institutoconsulplan.org.br.evil.test/getConc.aspx?key=1">Edital</a>'
                b'<a href="https://concurso.institutoconsulplan.org.br/ConsultaResultado.aspx?key=1">Consulta individual</a>'
                b'<a href="https://www.institutoconsulplan.org.br/getConc.aspx?key=1">Banca</a>')
        with patch('backend.collectors.documents.fetch', side_effect=[html, b'<h1>Concurso</h1>']) as download:
            result = enrich_observation(self.source, {'url': self.url})
        self.assertEqual(download.call_count, 2)
        self.assertEqual(len(result['documents']), 2)
        self.assertIsNone(bank_link('https://[bad/'))
        self.assertIsNone(bank_link('https://www.fumarc.com.br:8443/concursos/detalhe/a'))

    def test_registered_old_http_bank_link_is_upgraded_without_fetching_http(self):
        http = 'http://www.fumarc.com.br/concursos/detalhe/concurso-publico/148'
        https = 'https://www.fumarc.com.br/concursos/detalhe/concurso-publico/148'
        with patch('backend.collectors.documents.fetch', side_effect=[f'<a href="{http}">Banca organizadora FUMARC</a>'.encode(), b'<h1>Concurso</h1>']) as download:
            result = enrich_observation(self.source, {'url': self.url})
        self.assertEqual(download.call_args_list[-1].args[0], https)
        self.assertEqual(result['bank_discoveries'][0]['discovered_url'], http)

    def test_all_linked_documents_rotate_without_permanent_first_three_limit(self):
        html = '<p>Concurso publico</p>' + ''.join(f'<a href="/edital-{n}.pdf">Edital {n}</a>' for n in range(11))
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: html.encode() if url == self.url else b'%PDF-1.4\nexample'), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', [{'page': 1, 'text': 'Concurso'}])):
            first = enrich_observation(self.source, {'url': self.url})
            second = enrich_observation(self.source, {'url': self.url}, linked_document_offset=first['linked_document_batch']['next_offset'])
        urls = {doc['url'] for row in (first, second) for doc in row['documents']}
        self.assertEqual(len(urls), 12)
        self.assertEqual(len(first['document_inventory']), 11)
        self.assertEqual(first['linked_document_batch'], {'offset': 0, 'processed': 8, 'total_candidates': 11, 'next_offset': 8})
        self.assertEqual(second['linked_document_batch']['next_offset'], 0)
        self.assertEqual(second['linked_document_batch']['processed'], 3)

    def test_failed_pdf_does_not_prevent_later_pdf_and_backoff_advances_batch(self):
        source = self.historical_source()
        pdf = 'https://prefeitura.pbh.gov.br/edital.pdf'
        html = b'<p>Concurso publico</p><a href="/edital.pdf">Edital</a><a href="/gabarito.pdf">Gabarito</a>'
        retry = '2999-01-01T00:00:00+00:00'
        with patch('backend.collectors.documents.fetch', side_effect=[html, b'%PDF-1.4\nexample']) as download, patch('backend.collectors.documents.extract_pdf', return_value=('extracted', [])):
            result = enrich_observation(source, {'url': self.url}, {pdf: retry})
        self.assertEqual(download.call_count, 2)
        self.assertEqual(result['document_deferred'], [{'url': pdf, 'retry_at': retry}])
        self.assertEqual(result['document_errors'], [])
        self.assertEqual(result['documents'][-1]['kind'], 'answer_key')
        self.assertEqual(result['linked_document_batch']['processed'], 2)

    def test_it_exam_titles_and_final_keys_are_collected_but_candidate_lists_are_not(self):
        self.assertEqual(document_kind('https://www.fumarc.com.br/123.pdf', 'Caderno de prova 225: Analista Jud. Tecnologia da Informação'), 'exam')
        self.assertEqual(document_kind('https://www.fumarc.com.br/123.pdf', 'Caderno de prova 202: Analista Jud. Judiciária'), 'exam')
        self.assertEqual(document_kind('https://www.fumarc.com.br/gabarito_apos_recursos.pdf'), 'answer_key')
        for label in ('Resultado preliminar da prova objetiva', 'Edital de inscrições homologadas', 'Convocação de candidatos', 'Decisão de Recursos - Gabaritos Oficiais Preliminares', 'Edital N. 9/2024 - Nome de Pessoa', 'Anexo I – Habilitados após prova objetiva', 'Documentos exigidos para posse conforme edital'):
            self.assertIsNone(document_kind('https://www.fumarc.com.br/123.pdf', label))
        self.assertEqual(document_kind('https://www.fumarc.com.br/edital-abertura-inscricoes.pdf', 'Edital de abertura de inscrições'), 'edital')
        self.assertEqual(document_kind('https://www.fumarc.com.br/edital-concurso.pdf', 'Edital de abertura para candidatos com deficiência'), 'edital')

    def test_scope_evidence_keeps_literal_regime_and_workplace(self):
        pages = [{'page': 8, 'text': 'Regime jurídico: Lei nº 8.112\nLotação: Brasília/DF e Minas Gerais\nAnalista Judiciário - Tecnologia da Informação'}]
        evidence = candidate_evidence(pages)
        self.assertEqual({e['kind'] for e in evidence}, {'role', 'regime', 'workplace'})
        self.assertTrue(all(e['page'] == 8 for e in evidence))

    def test_split_pdf_table_retains_literal_role_context_and_ti_abbreviation(self):
        evidence = candidate_evidence([{'page': 4, 'text': 'Cargo / Especialidade\nAnalista de TI\nLotação: MG'}])
        role = next(item for item in evidence if item['kind'] == 'role')
        self.assertIn('Cargo / Especialidade\nAnalista de TI', role['passage'])
        workplace = next(item for item in evidence if item['kind'] == 'workplace')
        self.assertIn('Analista de TI\nLotação: MG', workplace['passage'])

    def test_prodabel_wrapped_clt_and_portuguese_registration_range_keep_same_page(self):
        pages = [{'page': 2, 'text': '1.5 O regime jurídico será o da Consolidação\ndas Leis do Trabalho – CLT.'},
                 {'page': 3, 'text': '3.1 As inscrições se realizarão exclusivamente via internet, das 16h00min do dia 7 de maio de 2024 às 16h00min\ndo dia 6 de junho de 2024, no site www.institutoconsulplan.org.br.'}]
        evidence = candidate_evidence(pages)
        regime = next(item for item in evidence if item['kind'] == 'regime')
        self.assertIn('Consolidação\ndas Leis do Trabalho – CLT', regime['passage'])
        self.assertTrue(any(item['kind'] == 'dates' and item['page'] == 3 and '6 de junho de 2024' in item['passage'] for item in evidence))

    def test_history_uses_stored_editions_and_evidenced_recent_similar_roles(self):
        focus = {'id': 'focus', 'title': 'Concurso 2026', 'institution': 'Universidade Alfa',
                 'source_url': 'https://alfa.edu.br/concursos/2026','source_definition':self.definition,
                 'details': {'it_roles': [{'title': 'Analista de Sistemas'}]},
                 'research_context': {'role_terms': ['Analista de Sistemas']}}
        stored = [dict(focus, title=f'Concurso {year}', source_url=f'https://alfa.edu.br/concursos/{year}')
                  for year in (2023, 2020, 2017)]
        similar = dict(focus, institution='Universidade Beta', title='Concurso 2025',
                       source_url='https://beta.edu.br/concursos/2025', lifecycle={'exam_date': '2025-06-01'})
        focus['history_candidates'] = stored + [similar]
        rows = history_candidates(focus, date(2026, 10, 31))
        self.assertEqual([row['edition_year'] for row in rows if row['relationship'] == 'same_contest'], [2026, 2023, 2020])
        self.assertEqual([row['institution'] for row in rows if row['relationship'] == 'similar'], ['Universidade Beta'])
        self.assertFalse(any(row['relationship'] == 'similar' for row in history_candidates(focus, date(2028, 10, 31))))

    def test_history_accepts_authorizations_without_notice_or_lifecycle_details(self):
        focus = {'id': 'future', 'title': 'Autorização 2026', 'institution': 'Universidade Alfa',
                 'source_url': 'https://www.gov.br/gestao/portaria','source_definition':self.definition, 'details': None, 'lifecycle': None}
        similar = {**focus, 'id': 'other', 'institution': 'Universidade Beta',
                   'source_url': 'https://www.gov.br/outro/edital', 'lifecycle': {'exam_date': '2026-06-10'}}
        rows = history_candidates({**focus, 'history_candidates': [similar]}, date(2026, 10, 31))
        self.assertEqual([row['url'] for row in rows], [focus['source_url']])

    def test_history_fetches_observed_booklet_and_reports_missing_other_editions(self):
        root = 'https://alfa.edu.br/concursos/2026'
        focus = {'id': 'focus', 'title': 'Concurso 2026', 'institution': 'Universidade Alfa', 'source_url': root,'source_definition':self.definition,
                 'history_candidates': [{'title': 'Concurso 2023', 'institution': 'Universidade Alfa',
                                          'source_url': 'https://alfa.edu.br/concursos/2023','source_definition':self.definition}]}
        pdf = 'https://alfa.edu.br/caderno-ti.pdf'
        def download(url, **kwargs):
            if url == root:
                return f'<p>Concurso</p><a href="{pdf}">Caderno de prova Analista de TI</a>'.encode()
            return b'%PDF-1.4\nexample' if url == pdf else b'<p>Arquivo oficial sem provas publicadas</p>'
        with patch('backend.collectors.documents.fetch', side_effect=download), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', [{'page': 1, 'text': 'Prova de TI'}])):
            result = collect_history(focus, date(2026, 10, 31))
        self.assertEqual(result['known_same_contest_editions'], 2)
        self.assertEqual(result['exam_editions_collected'], 1)
        self.assertEqual(result['observations'][1]['exam_availability'], 'not_found_or_unavailable')
        self.assertTrue(result['sweep_complete'])

    def test_discovery_queue_resumes_later_pages_and_retains_pdf_inventory(self):
        source = self.historical_source()
        root = self.url + '/comunicados'
        root_html = '<h1>Concurso publico</h1>' + ''.join(f'<a href="{root}/{n}">Comunicados {n}</a>' for n in range(6))
        def download(url, **kwargs):
            if url == root:
                return root_html.encode()
            if url.endswith('.pdf'):
                return b'%PDF-1.4\nexample'
            n = url.rsplit('/', 1)[-1]
            return f'<p>Concurso</p><a href="https://prefeitura.pbh.gov.br/caderno-ti-{n}.pdf">Caderno de prova de TI</a>'.encode()
        with patch('backend.collectors.documents.fetch', side_effect=download), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', [{'page': 1, 'text': 'Prova de TI'}])):
            first = enrich_observation(source, {'url': root})
            second = enrich_observation(source, {'url': root}, discovery_cursor=first['discovery_cursor'])
        self.assertEqual(len(first['discovery_cursor']['pending']), 3)
        self.assertIsNone(second['discovery_cursor'])
        self.assertEqual(len(second['document_inventory']), 6)
        self.assertEqual(len([doc for doc in second['documents'] if doc.get('kind') == 'exam']), 6)

    def test_invalid_discovery_queue_is_pruned_before_io(self):
        cursor = {'pending': ['https://evil.example/edital'], 'visited': [], 'inventory': [], 'banks': []}
        with patch('backend.collectors.documents.fetch') as download:
            result = enrich_observation(self.source, {'url': self.url}, discovery_cursor=cursor)
        download.assert_not_called()
        self.assertIsNone(result['discovery_cursor'])

    def test_history_accepts_registered_non_trt_official_source_and_rejects_unknown(self):
        focus = {'id': 'prodabel', 'title': 'PRODABEL', 'institution': 'PRODABEL', 'source_url': self.url,'source_definition':self.definition}
        self.assertEqual(history_candidates(focus, date(2026, 10, 31))[0]['url'], self.url)
        self.assertEqual(history_candidates({**focus, 'source_url': 'https://evil.example/edital'}, date(2026, 10, 31)), [])

    def test_pdf_literal_www_bank_url_is_discovered_without_inventing_contest_url(self):
        pages = [{'page': 1, 'text': 'Banca organizadora: www.concursosfcc.com.br'}]
        with patch('backend.collectors.documents.fetch', return_value=b'%PDF-1.4\nexample'), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', pages)):
            document = read_document(self.source, 'https://prefeitura.pbh.gov.br/edital.pdf')
        self.assertEqual(document['bank_links'][0]['id'], 'concursosfcc.com.br')
        self.assertEqual(document['bank_links'][0]['url'], 'https://www.concursosfcc.com.br')
        self.assertFalse(document['bank_links'][0]['contest_page'])

    def test_fgv_it_role_and_cns_type_code_identify_public_booklet(self):
        url = 'https://conhecimento.fgv.br/sites/default/files/concursos/area-apoio-especializado-tecnologia-da-informacaocns110-tipo-1.pdf'
        self.assertEqual(document_kind(url, 'Caderno de prova - Área Apoio Especializado - Tecnologia da Informação'), 'exam')
        self.assertEqual(document_kind(url.replace('conhecimento.fgv.br', 'outro-organizador.org.br'), 'Caderno de prova - Área Apoio Especializado - Tecnologia da Informação'), 'exam')
        self.assertEqual(document_kind('https://conhecimento.fgv.br/sites/default/files/concursos/comunicado-data-da-reaplicacao-das-provas-de-analista-judiciario-1.pdf', 'COMUNICADO'), 'amendment')
        self.assertEqual(document_kind('https://conhecimento.fgv.br/sites/default/files/concursos/comunicado-retificar-gabarito-e-anulacao-questao_0.pdf', 'COMUNICADO'), 'amendment')

    def test_named_non_it_provas_are_excluded_while_it_booklets_and_combined_keys_remain(self):
        url = 'https://www.fumarc.com.br/123.pdf'
        for label in ('Prova Analista Administrativo', 'Questões Técnico de Enfermagem', 'Prova Analista Judiciário - Área Judiciária'):
            self.assertEqual(document_kind(url, label), 'exam')
        self.assertEqual(document_kind('https://www.fumarc.com.br/prova_analista_administrativo.pdf'), 'exam')
        self.assertEqual(document_kind(url, 'Prova Analista de TI'), 'exam')
        self.assertEqual(document_kind(url, 'Caderno 105 - Técnico de Informática'), 'exam')
        self.assertEqual(document_kind(url, 'Gabarito Oficial - cargos de Analista'), 'answer_key')

    def test_media_type_follows_fetched_body_and_survives_failed_extraction(self):
        with patch('backend.collectors.documents.fetch', return_value=b'<p>Concurso</p>'):
            self.assertEqual(read_document(self.source, self.url)['media_type'], 'text/html')
        with patch('backend.collectors.documents.fetch', return_value=b'%PDF-1.4\nexample'), patch('backend.collectors.documents.extract_pdf', return_value=('extracted', [{'page': 1, 'text': 'Edital'}])):
            self.assertEqual(read_document(self.source, 'https://prefeitura.pbh.gov.br/edital.pdf')['media_type'], 'application/pdf')
        from backend.app.pdf_text import ExtractionError
        with patch('backend.collectors.documents.fetch', return_value=b'%PDF-1.4\nexample'), patch('backend.collectors.documents.extract_pdf', side_effect=ExtractionError('invalid PDF')):
            result = read_document(self.source, 'https://prefeitura.pbh.gov.br/edital.pdf')
        self.assertEqual(result['media_type'], 'application/pdf')
        self.assertEqual(result['status'], 'extraction_failed')


if __name__ == '__main__':
    unittest.main()
