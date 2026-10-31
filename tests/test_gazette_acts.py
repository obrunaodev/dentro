import copy
import json
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from backend.collectors.gazette_acts import extract_gazette_leads, extract_plaintext_links

FIXTURES = Path(__file__).parent / 'fixtures' / 'collectors' / 'gazette_acts'


def fixture(name):
    value = json.loads((FIXTURES / name).read_text())
    value['observation']['research_context']={'role_terms':['Informática','Tecnologia da Informação']}
    value['observation']['source_definition'] = {'role':'gazette','config':{'act_boundary':{'ignore_pattern':r'(?i)^minas gerais.*diário|^Documento assinado|^A autenticidade deste documento', 'end_pattern':r'^\s*(?:(?:\d+(?:[,.]\d+)?)\s+cm\s*-\s*)?\d{1,2}\s+(?P<id>\d{6,9})\s*-\s*\d+\s*$'}}}
    return value


def observation(text):
    return {'url': 'https://official.test/edition', 'caderno': 'Diário do Executivo',
            'jurisdiction_hint': 'MG', 'published_at': '2026-10-24', 'source_definition': {'role':'gazette', 'config': {'act_boundary': {'end_pattern': r'^\s*(?:(?:\d+(?:[,.]\d+)?)\s+cm\s*-\s*)?\d{1,2}\s+(?P<id>\d{6,9})\s*-\s*\d+\s*$'}}}, 'documents': [{
                'url': 'https://official.test/edition.pdf', 'sha256': '0' * 64,
                'archive_key': 'mg/' + '0' * 64, 'kind': 'gazette_page', 'status': 'extracted',
                'pages': [{'page': 12, 'text': text}]}]}


class GazetteActTest(unittest.TestCase):
    def test_form_editions_keep_distinct_act_urls_for_identical_text(self):
        text = ('CONCURSO PÚBLICO — EDITAL Nº 01/2026\n'
                'Cargo de Técnico de Informática. Regime celetista.\n3 cm -23 2270001 - 1')
        first, second = observation(text), observation(text)
        first['url'] += '#publication-first'
        second['url'] += '#publication-second'
        a = extract_gazette_leads('official', first)[0]
        b = extract_gazette_leads('official', second)[0]
        self.assertNotEqual(a['url'], b['url'])
        self.assertEqual(a['act_text'], b['act_text'])

    def test_actual_emater_publication_recovers_wrapped_official_and_bank_urls(self):
        data = fixture('mg_emater_2026_10_24.json')
        leads = extract_gazette_leads(data['source'], data['observation'])
        self.assertEqual(len(leads), 1)
        lead = leads[0]
        self.assertTrue(lead['url'].endswith('#ato-2273161'))
        self.assertEqual(lead['page'], 29)
        self.assertEqual(lead['notice_identifiers'][0]['identifier'], '01/2026')
        self.assertEqual([link['url'] for link in lead['literal_links']],
                         ['https://www.emater.mg.gov.br', 'https://www.gestaodeconcursos.com.br'])
        self.assertIn('\n', lead['literal_links'][1]['literal'])
        self.assertIn('EMATER-MG', lead['institution'])
        self.assertTrue(lead['documents'][0]['act_isolated'])
        self.assertEqual(lead['documents'][0]['url'], lead['url'])
        self.assertEqual(lead['documents'][0]['download_url'], data['observation']['documents'][0]['url'])
        self.assertFalse(lead['discovery']['it_mentioned'])
        self.assertNotIn('NOTIFICAÇÃO Nº 2036', lead['act_text'])
        self.assertEqual(lead['documents'][0]['sha256'], data['observation']['documents'][0]['sha256'])

    def test_actual_multiline_hemominas_opening_retains_it_vacancy_and_full_original(self):
        data = fixture('mg_hemominas_2024_11_26.json')
        original = data['observation']['documents'][0]
        leads = extract_gazette_leads('mg', data['observation'])
        self.assertEqual(len(leads), 1)
        lead = leads[0]
        self.assertEqual(lead['discovery']['kind'], 'opening')
        self.assertTrue(lead['discovery']['it_mentioned'])
        self.assertEqual(lead['discovery']['missing'], [])
        self.assertEqual(lead['notice_identifiers'][0]['identifier'], '01/2024')
        self.assertTrue(lead['documents'][0]['act_isolated'])
        self.assertEqual(lead['pages'], list(range(61, 71)))
        self.assertIn('Técnico de Informática', lead['act_text'])
        self.assertTrue(any(entry['kind'] == 'role' and entry['page'] == 65
                            for entry in lead['documents'][0]['evidence']))
        self.assertIn('https://www.selecon.org.br', [link['url'] for link in lead['literal_links']])
        self.assertNotIn('CONTRATOS DE NATUREZA ADMINISTRATIVA', lead['act_text'])
        self.assertEqual(lead['documents'][0]['archive_key'], original['archive_key'])
        self.assertEqual(lead['documents'][0]['sha256'], original['sha256'])

    def test_actual_it_continuation_is_never_merged_into_later_contest_as_an_isolated_act(self):
        data = fixture('mg_it_continuation_2026_10_27.json')
        leads = extract_gazette_leads('mg', data['observation'])
        it_leads = [lead for lead in leads if lead['discovery']['it_mentioned']]
        self.assertTrue(it_leads)
        self.assertTrue(all(not lead['documents'][0]['act_isolated'] for lead in it_leads))
        self.assertTrue(all('act_boundary' in lead['discovery']['missing'] for lead in it_leads))
        self.assertNotIn('opening', {lead['discovery']['kind'] for lead in it_leads})

    def test_actual_bh_nomination_remains_a_fragment_without_authoritative_act_boundaries(self):
        data = fixture('bh_nomination_2026_10_24.json')
        leads = extract_gazette_leads('bh_dom', data['observation'])
        self.assertTrue(leads)
        self.assertTrue(all(not lead['documents'][0]['act_isolated'] for lead in leads))
        self.assertTrue(any(lead['discovery']['kind'] == 'appointment_or_later_stage' for lead in leads))

    def test_unrelated_act_regimes_roles_and_links_are_not_combined(self):
        text = ('Secretaria de Estado de Administração\nCONCURSO PÚBLICO — EDITAL Nº 01/2026\n'
                'Cargo de Técnico de Informática. Regime celetista.\nwww.primeiro.gov.br\n3 cm -23 2270001 - 1\n'
                'CONCURSO PÚBLICO — EDITAL Nº 02/2026\nCargo de Enfermeiro. Regime estatutário.\n'
                'www.segundo.gov.br\n4 cm -23 2270002 - 1')
        leads = extract_gazette_leads('mg', observation(text))
        self.assertEqual(len(leads), 2)
        self.assertTrue(all(lead['documents'][0]['act_isolated'] for lead in leads))
        self.assertNotIn('Enfermeiro', leads[0]['act_text'])
        self.assertNotIn('celetista', leads[1]['act_text'])
        self.assertEqual(leads[0]['literal_links'][0]['url'], 'https://www.primeiro.gov.br')
        self.assertEqual(leads[1]['literal_links'][0]['url'], 'https://www.segundo.gov.br')

    def test_one_publication_with_multiple_contest_identifiers_requires_review(self):
        text = ('CONCURSO PÚBLICO\nEDITAL Nº 01/2026 e EDITAL Nº 02/2026\n'
                'Ficam convocados os candidatos dos dois editais para apresentação de documentos.\n3 cm -23 2270001 - 1')
        lead = extract_gazette_leads('mg', observation(text))[0]
        self.assertFalse(lead['documents'][0]['act_isolated'])
        self.assertIn('single_contest', lead['discovery']['missing'])

    def test_it_role_before_new_heading_cannot_be_attached_to_next_contest(self):
        text = ('Cargo: Técnico de Informática, regime celetista.\n'
                'EDITAL Nº 01/2026\nCONCURSO PÚBLICO para o cargo de Enfermeiro, regime estatutário.\n'
                '3 cm -23 2270001 - 1')
        lead = extract_gazette_leads('mg', observation(text))[0]
        self.assertFalse(lead['documents'][0]['act_isolated'])
        self.assertIn('act_boundary', lead['discovery']['missing'])

    def test_missing_pages_or_closing_marker_never_establish_complete_act(self):
        item = observation('CONCURSO PÚBLICO — EDITAL Nº 01/2026\nAbertura das inscrições para cargos efetivos.')
        first = extract_gazette_leads('mg', item)[0]
        self.assertFalse(first['documents'][0]['act_isolated'])
        item['documents'][0]['pages'].append({'page': 14, 'text': 'Continuação e anexos.\n3 cm -23 2270001 - 1'})
        second = extract_gazette_leads('mg', item)[0]
        self.assertFalse(second['documents'][0]['act_isolated'])

    def test_fragments_are_stable_and_input_is_unchanged(self):
        data = fixture('mg_emater_2026_10_24.json')
        before = copy.deepcopy(data)
        self.assertEqual(extract_gazette_leads('mg', data['observation']), extract_gazette_leads('mg', data['observation']))
        self.assertEqual(data, before)

    def test_same_act_fragment_is_stable_for_its_configured_edition(self):
        data = fixture('mg_emater_2026_10_24.json')
        first = extract_gazette_leads('configured', data['observation'])
        second = extract_gazette_leads('configured', data['observation'])
        self.assertEqual([item['url'] for item in first], [item['url'] for item in second])

    def test_url_reconstruction_retains_literal_and_rejects_malformed_ports(self):
        links = extract_plaintext_links([{'page': 8, 'text': 'www .institutoaocp .org .br\n'
                                          'https://www.site.gov.br:999999/x\n'
                                          'https:/ /www.site.gov.br/edital.pdf'}])
        self.assertEqual([link['url'] for link in links],
                         ['https://www.institutoaocp.org.br', 'https://www.site.gov.br/edital.pdf'])
        self.assertEqual(links[0]['literal'], 'www .institutoaocp .org .br')
        self.assertEqual(links[1]['page'], 8)

    def test_non_recruitment_competitions_and_other_document_kinds_are_ignored(self):
        item = observation('CONCURSO NACIONAL DE PRESÉPIOS\nPrêmios para apresentação de obras artísticas.\n3 cm -23 2270001 - 1')
        self.assertEqual(extract_gazette_leads('mg', item), [])
        item['documents'][0]['kind'] = 'edital'
        self.assertEqual(extract_gazette_leads('mg', item), [])


if __name__ == '__main__':
    unittest.main()
