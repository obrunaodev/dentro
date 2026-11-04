import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.collector_config import register_source

from backend.collectors.association import document_association, link_association, notice_references
from backend.collectors.documents import enrich_observation, read_document

FIXTURES = Path(__file__).parent / 'fixtures/collectors'
FILES = {item['file']: item for item in json.loads((FIXTURES / 'emater_notice_files.json').read_text())}


class NoticeAssociationTest(unittest.TestCase):
    def setUp(self):
        self.source = register_source('https://www.mg.gov.br/', allowed_hosts=['www.jornalminasgerais.mg.gov.br','www.mg.gov.br','www.emater.mg.gov.br','prefeitura.pbh.gov.br','www.fumarc.com.br'])['id']
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.parent = 'https://www.jornalminasgerais.mg.gov.br/edicao-do-dia?dados=original#ato-2273161'
        self.context = {'url': self.parent, 'title': 'EMATER-MG — Edital01/2026',
                        'institution': 'Empresa de Assistência Técnica e Extensão Rural EMATER-MG',
                        'notice_identifiers': [{'identifier': '01/2026'}],
                        'diary_origin': {'act_url': self.parent, 'act_isolated': True}}
        self.context['source_authorities'] = [{'url': item['source_url'], 'role': 'document',
            'discovered_from': self.parent, 'evidence': 'Official document link (test fixture)'} for item in FILES.values()]
        self.context['source_authorities'].append({'url': 'https://fundep.selecao.net.br/informacoes/71/',
            'role': 'organizer', 'discovered_from': self.parent, 'evidence': 'Banca organizadora (test fixture)'})

    def test_reference_parser_normalizes_notice_numbers_but_does_not_parse_full_dates(self):
        self.assertEqual(notice_references('RETIFICAÇÃO DO EDITAL DE CONCURSO PÚBLICO\nEMATER-MG nº001/2015'), ['1/2015'])
        self.assertEqual(notice_references('CONCURSO PÚBLICO 001/2026'), ['1/2026'])
        self.assertEqual(notice_references('Concurso público, inscrições em 05/06/2018.'), [])

    def test_institution_archive_link_and_caption_date_are_unassociated(self):
        root = 'https://www.emater.mg.gov.br'
        current = root + '/portal.do?flagweb=novosite_concurso_publico&grupo=1193'
        old = root + '/portal.do?flagweb=novosite_concurso_publico&grupo=303'
        old_file = FILES['emater_2015_reopened_2018.pdf']['source_url']
        html = (f'<nav><a href="{current}">Concurso Público 001/2026</a>'
                f'<a href="{old}">Concursos Públicos Encerrados</a></nav>'
                f'<div><a href="{old_file}">Novo Edital do Concurso Público</a> 05/06/2018</div>').encode()
        with patch('backend.collectors.documents.fetch', return_value=html):
            document = read_document(self.source, root, self.context)
        # A global menu may guide listing discovery, but cannot become this act's document chain.
        self.assertEqual(document['related_pages'], [])
        self.assertEqual(document['linked_documents'], [])
        self.assertEqual({item['url'] for item in document['unassociated_links']}, {old_file})

    def test_legacy_pending_archive_is_visited_without_discovering_its_old_pdfs(self):
        archive = 'https://www.emater.mg.gov.br/portal.do?flagweb=novosite_concurso_publico&grupo=303'
        old_file = FILES['emater_2015_reopened_2018.pdf']['source_url']
        html = f'<nav>Concurso Público001/2026</nav><h1>Concurso Público001/2015</h1><a href="{old_file}">Novo Edital do Concurso Público</a>'.encode()
        cursor = {'pending': [archive], 'visited': [self.parent], 'inventory': [], 'banks': []}
        with patch('backend.collectors.documents.fetch', return_value=html) as fetch:
            result = enrich_observation(self.source, self.context, discovery_cursor=cursor)
        self.assertEqual(fetch.call_count, 1)
        self.assertIsNone(result['discovery_cursor'])
        self.assertEqual(result['document_inventory'], [])
        document = result['documents'][0]
        self.assertEqual(document['relationship'], 'unassociated')
        self.assertEqual(document['notice_association']['observed'], ['1/2015'])
        self.assertNotIn('diary_origin', document)
        self.assertEqual(document['discovery_origin']['act_url'], self.parent)

    def test_existing_poisoned_inventory_keeps_correct_annex_tail_and_quarantines_2018_opening(self):
        schedule = FILES['emater_2026_schedule.pdf']
        old = FILES['emater_2015_reopened_2018.pdf']
        inventory = [{'url': f'https://www.emater.mg.gov.br/completed-{index}.pdf',
                      'kind': 'edital', 'label': 'Edital01/2026', 'discovered_from': self.parent} for index in range(8)]
        inventory.extend([{'url': schedule['source_url'], 'kind': 'amendment', 'label': 'ANEXO VII - Cronograma previsto',
                           'discovered_from': 'https://fundep.selecao.net.br/informacoes/71/'},
                          {'url': old['source_url'], 'kind': 'edital', 'label': 'Novo Edital do Concurso Público',
                           'discovered_from': 'https://www.emater.mg.gov.br/portal.do?flagweb=novosite_concurso_publico&grupo=303'}])
        cursor = {'pending': [], 'visited': [self.parent], 'inventory': inventory, 'banks': [],
                  'origins': {'https://fundep.selecao.net.br/informacoes/71/': self.parent}}
        bodies = {item['source_url']: (FIXTURES / item['file']).read_bytes() for item in (schedule, old)}
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: bodies[url]) as fetch:
            result = enrich_observation(self.source, self.context, linked_document_offset=8, discovery_cursor=cursor)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [schedule['source_url'], old['source_url']])
        current, legacy = result['documents']
        self.assertEqual(current['notice_association']['status'], 'matched_notice')
        self.assertEqual(current['relationship'], 'observed_link')
        self.assertEqual(legacy['notice_association']['status'], 'mismatched_notice')
        self.assertEqual(legacy['notice_association']['observed'], ['1/2015'])
        self.assertEqual(legacy['relationship'], 'unassociated')
        self.assertEqual(legacy['sha256'], old['sha256'])
        self.assertNotIn('diary_origin', legacy)
        self.assertEqual(result['linked_document_batch']['next_offset'], 0)
        self.assertEqual(result['document_errors'], [])

    def test_current_full_opening_and_intentional_history_remain_available(self):
        record = FILES['emater_2026_base.pdf']
        body = (FIXTURES / record['file']).read_bytes()
        self.assertEqual(hashlib.sha256(body).hexdigest(), record['sha256'])
        with patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(self.source, record['source_url'], self.context, discovered_from=self.parent)
        self.assertEqual(document_association(document, self.context)['status'], 'matched_notice')
        self.assertIsNone(document_association(document, {'relationship': 'similar'}))
        self.assertIsNone(document_association(document, {'relationship': 'same_contest'}))

    def test_later_numbered_act_requires_one_explicit_matching_governed_notice(self):
        text = 'EDITAL 20/2026 DE HOMOLOGAÇÃO. Homologa o resultado final do concurso público regido pelo Edital 01/2026.'
        document = {'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}
        self.assertEqual(document_association(document, self.context)['status'], 'matched_notice')
        self.assertIsNone(link_association(text, self.context))
        document['pages'][0]['text'] += ' Também referente ao Edital 02/2026.'
        self.assertEqual(document_association(document, self.context)['status'], 'mismatched_notice')


if __name__ == '__main__':
    unittest.main()
