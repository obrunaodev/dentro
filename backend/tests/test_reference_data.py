import json
import unittest
from pathlib import Path

from app.assessment import normalized
from app.evidence_text import role_is_job
from app.regions import validate_preferences
from app.research_context import interest_pattern
from collectors.registry import collection_targets, validate_source
from reference_data import research_terms, source_directory


def preferences():
    vocabulary = research_terms()
    return {'scopes': ['federal', 'state', 'municipal'],
            'branches': ['executive', 'legislative', 'judiciary', 'independent'],
            'states': [{'code': 'MG', 'name': 'Minas Gerais', 'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]}],
            'search_terms': vocabulary['search_terms'], 'role_terms': vocabulary['role_terms']}


class ReferenceDataTest(unittest.TestCase):
    def test_autonomous_institutions_have_official_roots_without_unverified_readers(self):
        entries = source_directory({**preferences(), 'scopes': ['state'], 'branches': ['independent']})['items']
        roots = {item['url']: item for item in entries}
        for url in ('https://www.mpmg.mp.br/', 'https://defensoria.mg.def.br/'):
            self.assertIn(url, roots)
            self.assertIsNone(roots[url]['definition'])
            self.assertEqual(roots[url]['collection_status'], 'unvalidated')

    def test_district_court_remains_available_in_federal_df_search(self):
        selected = {**preferences(), 'scopes': ['federal'], 'branches': ['judiciary'],
                    'states': [{'code': 'DF', 'name': 'Distrito Federal', 'cities': []}]}
        entries = source_directory(selected)['items']
        court = next(item for item in entries if item['url'] == 'https://www.tjdft.jus.br/')
        self.assertEqual(court['jurisdiction'], 'federal')
        self.assertEqual(court['geography']['state'], 'DF')
        self.assertEqual(len(collection_targets([{**selected, 'sources': [court['definition']]}])), 1)

    def test_federal_publisher_is_discovered_outside_selected_workplace(self):
        from reference_data import _read
        dataset = _read('official_sources.json')
        original = next(item for item in dataset['sources'] if item['jurisdiction'] == 'federal')
        dataset['sources'] = [{**original, 'workplace_states': ['SP']}]
        selected = {**preferences(), 'scopes': ['federal'], 'branches': [original['branch']]}
        self.assertEqual([item['url'] for item in source_directory(selected, dataset)['items']], [original['url']])

    def test_workplace_state_filter_remains_for_nonfederal_sources(self):
        from reference_data import _read
        dataset = _read('official_sources.json')
        original = next(item for item in dataset['sources'] if item['jurisdiction'] == 'federal')
        dataset['sources'] = [{**original, 'jurisdiction': 'state', 'definition': None,
                               'geography': {'state': 'MG', 'municipality_id': None}, 'workplace_states': ['SP']}]
        selected = {**preferences(), 'scopes': ['state'], 'branches': [original['branch']]}
        self.assertEqual(source_directory(selected, dataset)['items'], [])

    def test_mixed_scope_keeps_valid_pairs_and_never_invents_municipal_judiciary(self):
        selected = {**preferences(), 'scopes': ['federal', 'municipal'],
                    'branches': ['executive', 'judiciary']}
        result = source_directory(selected)
        pairs = {(item['jurisdiction'], item['branch']): item['status'] for item in result['coverage']}
        self.assertNotEqual(pairs['federal', 'judiciary'], 'not_applicable')
        self.assertNotEqual(pairs['municipal', 'executive'], 'not_applicable')
        self.assertEqual(pairs['municipal', 'judiciary'], 'not_applicable')
        self.assertFalse(any(item['jurisdiction'] == 'municipal' and item['branch'] == 'judiciary'
                             for item in result['items']))

    def test_seeded_terms_fit_persistence_and_remain_independent_copies(self):
        value = preferences()
        self.assertEqual(validate_preferences(value, require_research=True), value)
        self.assertGreater(len(value['role_terms']), 100)
        vocabulary = research_terms()
        vocabulary['role_terms'].clear()
        self.assertGreater(len(research_terms()['role_terms']), 100)
        self.assertTrue(all(len(item['sha256']) == 64 for item in vocabulary['provenance']))
        with self.assertRaises(ValueError):
            validate_preferences({**value, 'role_terms': ['role ' + str(index) for index in range(501)]})

    def test_any_job_family_can_qualify_but_generic_roles_and_syllabi_do_not(self):
        pattern = interest_pattern({'research_context': preferences()}, normalized)
        for title in ('Tecnologista – Tecnologia da Informação', 'Perito – Computação',
                      'Auditor de Controle Externo – Segurança da Informação', 'Assistente – Informática', 'Tecnologista – TI',
                      'Professor – Ciência da Computação', 'Administrador de banco de dados',
                      'Pesquisador em ciências da computação e informática', 'Engenheiro de software'):
            with self.subTest(title=title):
                self.assertTrue(role_is_job({'passage': 'Cargo: ' + title + '. Vagas: 2.'}, pattern, normalized))
        for text in ('Cargo: Analista administrativo. Conteúdo programático: informática básica.',
                     'Cargo: Técnico administrativo. Requisitos: graduação em informática.',
                     'Cargo: Analista. Vagas: 2.', 'Cargo: Programador visual gráfico.',
                     'Cargo: Administrador. Atribuições: utilizar sistemas de informação.'):
            with self.subTest(text=text):
                self.assertFalse(role_is_job({'passage': text}, pattern, normalized))
        self.assertTrue(role_is_job({'passage': 'Cargo anterior: requisitos: graduação em direito. '
                                    '010 Perito – Computação. Vagas: 2.'}, pattern, normalized))
        generic = interest_pattern({'research_context': {'role_terms': ['Analista', 'Técnico', 'Perito']}}, normalized)
        self.assertFalse(role_is_job({'passage': 'Cargo: Analista administrativo. Vagas: 2.'}, generic, normalized))

    def test_directory_is_region_and_power_scoped_without_claiming_complete_coverage(self):
        value = preferences()
        result = source_directory(value)
        self.assertFalse(result['national_summary']['complete'])
        self.assertEqual(result['national_summary']['states'], 27)
        self.assertGreater(result['national_summary']['municipalities'], 5500)
        for item in result['items']:
            if item['jurisdiction'] != 'federal':
                self.assertEqual(item['geography']['state'], 'MG')
            if item['jurisdiction'] == 'municipal':
                self.assertEqual(item['geography']['municipality_id'], '3106200')
            self.assertEqual(item['collection_status'], 'unvalidated')
        self.assertTrue(any(item['status'] == 'discovered' for item in result['coverage']))
        self.assertTrue(all(not item['verified_collection'] for item in result['coverage']))
        limited = source_directory({**value, 'branches': ['legislative']})
        self.assertTrue(limited['items'])
        self.assertTrue(all(item['branch'] == 'legislative' for item in limited['items']))
        preview = source_directory({**value, 'branches': []})
        self.assertEqual(len(preview['items']), len(result['items']))
        self.assertEqual(collection_targets([{**value, 'branches': [], 'sources': [
            item['definition'] for item in preview['items'] if item['definition']]}]), [])

    def test_imported_definitions_use_existing_crawler_and_require_explicit_account_selection(self):
        value = preferences()
        self.assertEqual(collection_targets([value]), [])
        definitions = [item['definition'] for item in source_directory(value)['items'] if item['definition']]
        self.assertTrue(definitions)
        for definition in definitions:
            self.assertEqual(validate_source(definition), definition)
        targets = collection_targets([{**value, 'sources': definitions}])
        self.assertTrue(targets)
        self.assertTrue(all(item['research_context']['role_terms'] == sorted(set(value['role_terms'])) for item in targets))

    def test_each_query_is_a_separate_resumable_job_instead_of_an_accidental_and_search(self):
        value = preferences()
        definition = next(item['definition'] for item in source_directory(value)['items'] if item['definition'])
        definition['config']['search_mode'] = 'each'
        targets = collection_targets([{**value, 'sources': [definition]}])
        self.assertEqual(len(targets), len(value['search_terms']))
        self.assertEqual({tuple(item['research_context']['search_terms']) for item in targets},
                         {(term,) for term in value['search_terms']})
        self.assertEqual(len({item['id'] for item in targets}), len(targets))
        with self.assertRaises(ValueError):
            validate_source({**definition, 'config': {'search_mode': 'unsupported'}})

    def test_every_inventory_entry_has_provenance_and_valid_canonical_geography(self):
        dataset = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/official_sources.json').read_text())
        cities = {item['id']: item for item in dataset['municipalities']}
        for source in dataset['sources']:
            self.assertTrue(source['provenance_url'].startswith('https://'))
            if source['definition']:
                validate_source(source['definition'])
                self.assertTrue('protocol' in source or 'text/html' in source['http_check']['content_type'])
            if source['jurisdiction'] == 'municipal':
                city = cities[source['geography']['municipality_id']]
                self.assertEqual(city['state'], source['geography']['state'])
