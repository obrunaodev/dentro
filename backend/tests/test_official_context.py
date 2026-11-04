import copy
import json
import unittest
from pathlib import Path

from app.official_context import document_metadata, official_documents
from research_fixtures import authorize_fixture_documents


EMATER = Path(__file__).parent / 'fixtures' / 'official_context' / 'emater_2015_2026.json'


class OfficialContextTest(unittest.TestCase):
    def test_v2_documents_do_not_inherit_legacy_hostname_permissions(self):
        legacy = {'url': 'https://official.org.br/concurso', 'title': 'Concurso', 'documents': [
            {'url': 'https://official.org.br/edital.pdf', 'pages': [{'page': 1, 'text': 'Edital'}]}]}
        self.assertEqual(len(official_documents([legacy])), 1)
        self.assertEqual(official_documents([{**legacy, 'ingestion_version': 2}]), [])

    def test_explicit_namespace_blocks_sibling_documents_even_for_old_records(self):
        observation = {'url': 'https://official.org.br/orgao-a/concurso', 'title': 'Concurso', 'source_definition': {
            'role': 'institution', 'allowed_hosts': ['official.org.br'], 'path_prefix': '/orgao-a', 'config': {}},
            'documents': [{'url': 'https://official.org.br/orgao-b/edital.pdf', 'pages': []},
                          {'url': 'https://official.org.br/orgao-a/edital.pdf', 'pages': []}]}
        self.assertEqual([item['url'] for item in official_documents([observation])],
                         ['https://official.org.br/orgao-a/edital.pdf'])

    def test_current_contest_excludes_other_editions_but_preserves_explicit_history(self):
        root = 'https://official.org.br/concurso'
        focus = {'source_url': root + '/2023/edital.pdf', 'details': {'notice_id': '1/2023'}}
        documents = [
            {'url': root + '/2023/edital.pdf', 'pages': [{'page': 1, 'text': 'EDITAL Nº 1/2023'}]},
            {'url': root + '/2017/edital.pdf', 'pages': [{'page': 1, 'text': 'EDITAL Nº 1/2017'}]},
            {'url': root + '/2004/prova.pdf', 'pages': [{'page': 1, 'text': 'Prova de Tecnologia da Informação'}]}]
        observation = {'url': root, 'title': 'Concurso', 'documents': documents}
        result = official_documents([observation], focus=focus)
        self.assertEqual([document['url'] for document in result], [focus['source_url']])
        self.assertTrue(result[0]['is_primary_notice'])
        documents[1]['relationship'] = 'same_contest'
        self.assertEqual(len(official_documents([observation], focus=focus)), 2)
        old_excerpt = {'url': root + '/2017/summary', 'title': 'Edital 1/2017', 'excerpt': 'Concurso público 1/2017'}
        self.assertEqual(len(official_documents([observation, old_excerpt], focus=focus)), 2)

    def test_unrelated_legacy_websites_and_social_documents_are_excluded(self):
        observation = {'url': 'https://official.org.br/concurso', 'title': 'Concurso', 'documents': [
            {'url': 'https://www.youtube.com/watch?v=edital', 'pages': [{'page': 1, 'text': 'Concurso'}]},
            {'url': 'https://news.org.br/edital.pdf', 'pages': [{'page': 1, 'text': 'Concurso'}]},
            {'url': 'https://official.org.br/edital.pdf', 'pages': [{'page': 1, 'text': 'Concurso'}]}]}
        self.assertEqual([document['url'] for document in official_documents([observation])],
                         ['https://official.org.br/edital.pdf'])
        self.assertEqual(len(observation['documents']), 3)

    def test_real_emater_2015_documents_do_not_contaminate_2026_library(self):
        observation = authorize_fixture_documents(json.loads(EMATER.read_text()))
        archived = copy.deepcopy(observation)
        documents = official_documents([observation])
        urls = {document['url'] for document in documents}
        self.assertEqual(len(documents), 11)
        for identifier in ('19312', '19359', '16859', '16801'):
            self.assertNotIn('https://www.emater.mg.gov.br/download.do?id=' + identifier, urls)
        self.assertIn('https://www.emater.mg.gov.br/download.do?id=93386', urls)
        for filename in ('5552a0a7-51fc-4dc8-8b7d-e7bd29ca1d37.pdf',
                         'b92f002f-72cf-4a1f-9b9f-82c8d95999e4.pdf',
                         '14de0a6a-f200-4560-9c6a-cf708edbc823.pdf',
                         'fdf51203-43e5-44dc-9a88-658480df48fb.pdf',
                         '926ff5bb-951b-4145-be85-731498c4ab32.pdf',
                         '88b3a8b1-678f-47df-9b07-982d98bcd36d.pdf',
                         'a310e0b5-5c17-4aed-8b3c-f42c29a0c7b5.pdf'):
            self.assertIn('https://anexos-r2.selecao.net.br/uploads/590/concursos/71/anexos/' + filename, urls)
        self.assertEqual(observation, archived)

    def test_unknown_notice_identity_is_retained_without_inference(self):
        observation = authorize_fixture_documents(json.loads(EMATER.read_text()))
        observation['documents'] = [document for document in observation['documents']
                                    if document['url'].endswith('id=19315')]
        self.assertEqual(len(official_documents([observation])), 1)

    def test_unanchored_notice_numbers_do_not_establish_a_mismatch(self):
        observation = authorize_fixture_documents(json.loads(EMATER.read_text()))
        observation.pop('diary_origin')
        self.assertEqual(len(official_documents([observation])), len(observation['documents']))

    def test_explicitly_unassociated_documents_are_hidden_without_deleting_archive(self):
        observation = authorize_fixture_documents(json.loads(EMATER.read_text()))
        document = next(document for document in observation['documents']
                        if document['url'].endswith('id=19315'))
        document.update(relationship='unassociated', notice_association={
            'status': 'unconfirmed_notice', 'expected': ['1/2026'], 'observed': []})
        observation['documents'] = [document]
        self.assertEqual(official_documents([observation]), [])
        self.assertEqual(len(observation['documents']), 1)
        self.assertTrue(observation['documents'][0]['pages'])

    def test_later_quarantine_removes_a_previously_unknown_document_version(self):
        older = authorize_fixture_documents(json.loads(EMATER.read_text()))
        older['documents'] = [document for document in older['documents']
                              if document['url'].endswith('id=19315')]
        latest = copy.deepcopy(older)
        latest['documents'][0]['relationship'] = 'unassociated'
        archived = copy.deepcopy([older, latest])
        self.assertEqual(official_documents([older, latest]), [])
        self.assertEqual([older, latest], archived)
        historical = copy.deepcopy(older)
        historical['relationship'] = 'same_contest'
        self.assertEqual(len(official_documents([older, latest, historical])), 1)

    def test_intentional_historical_and_similar_exam_relationships_are_retained(self):
        for relationship in ('same_contest', 'similar'):
            for placement in ('observation', 'document'):
                with self.subTest(relationship=relationship, placement=placement):
                    observation = authorize_fixture_documents(json.loads(EMATER.read_text()))
                    document = next(document for document in observation['documents']
                                    if document['url'].endswith('id=19312'))
                    observation['documents'] = [document]
                    target = observation if placement == 'observation' else document
                    target['relationship'] = relationship
                    self.assertEqual(len(official_documents([observation])), 1)

    def test_merges_latest_versions_and_preserves_text_after_failed_check(self):
        def observation(digest, pages):
            return authorize_fixture_documents({'title': 'Concurso', 'url': 'https://official.example.org/concurso', 'documents': [
                {'url': 'https://bank.example.org/prova.pdf', 'kind': 'exam', 'status': 'extracted',
                 'sha256': digest, 'pages': pages}]})
        old = observation('old', [{'page': 1, 'text': 'texto antigo'}])
        latest = observation('latest', [{'page': 2, 'text': 'texto corrigido'}])
        warning = {'code': 'unicode_normalized', 'nul_replacements': 1,
                   'unpaired_surrogate_replacements': 0, 'surrogate_pairs_decoded': 0}
        latest['documents'][0]['text_normalization'] = warning
        failed = observation('latest', [])
        documents = official_documents([old, latest, failed])
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]['pages'], [{'page': 2, 'text': 'texto corrigido'}])
        self.assertEqual(documents[0]['sha256'], 'latest')
        metadata = document_metadata(documents)[0]
        self.assertEqual(metadata['kind'], 'exam')
        self.assertEqual(metadata['extracted_pages'], 1)
        self.assertEqual(metadata['text_normalization'], warning)
        self.assertNotIn('pages', metadata)
        self.assertEqual(metadata['url'], 'https://bank.example.org/prova.pdf')

    def test_changed_unextractable_document_does_not_reuse_outdated_text(self):
        older = {'title': 'Edital', 'url': 'https://official.example', 'documents': [
            {'url': 'https://official.example/edital.pdf', 'sha256': 'old', 'status': 'extracted',
             'pages': [{'page': 1, 'text': 'prazo antigo'}]}]}
        newer = {'title': 'Edital', 'url': 'https://official.example', 'documents': [
            {'url': 'https://official.example/edital.pdf', 'sha256': 'new', 'status': 'needs_ocr', 'pages': []}]}
        document = official_documents([older, newer])[0]
        self.assertEqual(document['sha256'], 'new')
        self.assertEqual(document['pages'], [])

    def test_workbook_excerpt_keeps_row_reference(self):
        observation = {'title': 'Autorização', 'url': 'https://official.example/ato',
                       'workbook_url': 'https://official.example/planilha.xlsx',
                       'sheet': 'Autorizações', 'row': '12', 'excerpt': 'texto literal'}
        document = official_documents([observation])[0]
        self.assertEqual(document['url'], observation['workbook_url'])
        self.assertEqual(document['status'], 'excerpt_only')
        self.assertEqual(document['pages'][0]['page'], 'Autorizações, linha 12')
        self.assertEqual(document['pages'][0]['text'], 'texto literal')

    def test_rotating_listing_does_not_replace_full_text_with_excerpt(self):
        collected = {'title': 'Concurso', 'url': 'https://official.example/ato', 'relationship': 'similar',
                     'documents': [{'url': 'https://official.example/ato', 'sha256': 'abc', 'status': 'extracted',
                                    'pages': [{'page': 1, 'text': 'texto completo'}]}]}
        listing = {'title': 'Concurso', 'url': collected['url'], 'excerpt': 'trecho da busca'}
        document = official_documents([collected, listing])[0]
        self.assertEqual(document['pages'][0]['text'], 'texto completo')
        self.assertEqual(document['relationship'], 'similar')


class PublicationOrderTest(unittest.TestCase):
    def test_publication_dates_are_chronological_and_unknown_dates_are_last(self):
        observations = [
            {'title': 'Sem data', 'url': 'https://official.example/unknown', 'excerpt': 'Sem data'},
            {'title': 'Retificação', 'url': 'https://official.example/later', 'excerpt': 'Retificação', 'published_at': '02/10/2026'},
            {'title': 'Edital', 'url': 'https://official.example/first', 'excerpt': 'Edital', 'published_at': '2026-09-01'},
        ]
        documents = document_metadata(official_documents(observations))
        self.assertEqual([item['title'] for item in documents], ['Edital', 'Retificação', 'Sem data'])
        self.assertEqual(documents[0]['published_at'], '2026-09-01')
