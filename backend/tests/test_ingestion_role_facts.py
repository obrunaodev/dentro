import hashlib
import unittest

from app.ingestion_role_facts import extract_role_facts


class RoleFactsTest(unittest.TestCase):
    def test_unconfirmed_titles_can_support_scope_without_confirming_it(self):
        text = 'Quadro de cargos e vagas\nCargo: Técnico administrativo\nRegime estatutário.\nLocal de trabalho: AA.'
        roles = extract_role_facts(self.document(text), {'role_terms': ['Informática'],
            'policy': {'generic_role_families': []}}, [{'code': 'AA', 'name': 'Fixture state'}], include_unconfirmed=True)
        role, = roles
        self.assertIsNone(role['is_it'])
        self.assertEqual(role['evidence']['is_it'], [])
        self.assertEqual(role['title'], 'Técnico administrativo')
        self.assertEqual(self.extract(text), [])

    def document(self, text):
        return {'url': 'https://publisher.example.org/edital.pdf', 'sha256': hashlib.sha256(text.encode()).hexdigest(),
            'pages': [{'page': 2, 'text': text, 'validation': {'accepted': True}}]}

    def extract(self, text):
        return extract_role_facts(self.document(text), {'role_terms': ['Analista', 'Técnico', 'Tecnologia da informação', 'Informática'],
            'policy': {'generic_role_families': ['Analista', 'Técnico']}}, [{'code': 'AA', 'name': 'Fixture state'}])

    def test_explicit_role_has_cited_it_regime_and_workplace(self):
        text = 'Quadro de cargos e vagas\nCargo: Analista\nEspecialidade: Tecnologia da informação\nRegime estatutário.\nLocal de trabalho: AA.'
        role, = self.extract(text)
        self.assertTrue(role['is_it'])
        self.assertEqual(role['regime'], 'statutory')
        self.assertEqual(role['workplaces'], [{'state': 'AA', 'basis': 'explicit_role_workplace'}])
        self.assertEqual(role['evidence']['regime'][0]['page'], 2)
        self.assertIn('Regime estatutário.', role['evidence']['regime'][0]['passage'])

    def test_another_job_cannot_supply_its_regime_or_workplace(self):
        text = ('Quadro de cargos e vagas\nCargo: Analista\nEspecialidade: Tecnologia da informação\n'
            'Cargo: Assistente administrativo\nRegime celetista.\nLocal de trabalho: AA.')
        role, = self.extract(text)
        self.assertIsNone(role['regime'])
        self.assertEqual(role['workplaces'], [])

    def test_unrelated_next_field_cannot_supply_workplace(self):
        for field in ('Local de prova: Fixture state', 'Endereço da banca: Fixture state',
                      'Requisitos: experiência em Fixture state'):
            with self.subTest(field=field):
                role, = self.extract('Quadro de vagas\nCargo: Analista de Informática\n'
                                     'Lotação: a definir\n' + field)
                self.assertEqual(role['workplaces'], [])

    def test_workplace_on_same_line_remains_cited(self):
        role, = self.extract('Quadro de vagas\nCargo: Analista de Informática\n'
                             'Lotação: Fixture state\nLocal de prova: outro local')
        self.assertEqual(role['workplaces'], [{'state': 'AA', 'basis': 'explicit_role_workplace'}])
        self.assertEqual(role['evidence']['workplaces'][0]['page'], 2)

    def test_municipality_only_workplace_requires_unique_registry_name(self):
        reference = {'role_terms': ['Informática'], 'policy': {'generic_role_families': []}}
        cities = [{'name': 'Vale Azul', 'state': 'AA'}, {'name': 'Porto Velho', 'state': 'AA'},
                  {'name': 'Porto Velho', 'state': 'BB'}, {'name': 'Águas Novas', 'state': 'BB'}]
        for place, expected in [('Vale Azul', ['AA']), ('vale azul', ['AA']), ('Porto Velho', []),
                                ('Aguas Novas', ['BB']),
                                ('Vale Azul e outras cidades', []), ('cidade não cadastrada', [])]:
            with self.subTest(place=place):
                document = self.document('Quadro de vagas\nCargo: Analista de Informática\nLotação: ' + place)
                role, = extract_role_facts(document, reference, [], cities)
                self.assertEqual([item['state'] for item in role['workplaces']], expected)
                self.assertEqual(bool(role['evidence']['workplaces']), bool(expected))

    def test_generic_role_and_it_requirement_cannot_confirm_an_it_role(self):
        text = 'Quadro de cargos e vagas\nCargo: Analista\nRequisitos: informática básica.\nRegime estatutário.'
        self.assertEqual(self.extract(text), [])

    def test_flattened_columns_cannot_turn_it_requirements_into_a_specialty(self):
        for title in ('Analista administrativo | Requisitos: informática básica.',
                      'Analista administrativo|Requisitos: informática básica.',
                      'Analista administrativo Requisitos: informática básica.',
                      'Analista | Especialidade: Administração | Requisitos: informática básica.'):
            self.assertEqual(self.extract('Quadro de cargos e vagas\nCargo: ' + title), [])
        role, = self.extract('Quadro de cargos e vagas\nCargo: Analista | Especialidade: Informática | Requisitos: superior.')
        self.assertNotIn('Requisitos', role['title'])
        self.assertIn('Informática', role['title'])
        self.assertEqual(role['title'], 'Analista — Informática')

    def test_syllabus_and_unlocated_job_example_cannot_establish_vacancies(self):
        for text in ('Conteúdo programático\nCargo: Analista de Informática\nRegime celetista.',
                     'Quadro de vagas\nConteúdo programático\nCargo: Analista de Informática\nRegime celetista.',
                     'Cargo: Analista de Informática\nRegime celetista.'):
            self.assertEqual(self.extract(text), [])

    def test_conflicting_regimes_remain_unknown(self):
        role, = self.extract('Quadro de cargos e vagas\nCargo: Analista de Informática\nRegime estatutário e regime celetista.')
        self.assertIsNone(role['regime'])
        self.assertTrue(role['regime_conflict'])
        self.assertTrue(role['evidence']['regime'])

    def test_later_syllabus_cannot_supply_employment_or_workplace(self):
        role, = self.extract('Quadro de cargos e vagas\nCargo: Analista de Informática\nConteúdo programático\nRegime celetista. Local de trabalho: AA.')
        self.assertIsNone(role['regime'])
        self.assertEqual(role['workplaces'], [])

    def test_numbered_job_sections_are_not_confused_with_syllabus_or_requirements(self):
        job = ('3.3 CARGO 3: TÉCNICO DE LABORATÓRIO/ÁREA - INFORMÁTICA\n'
               '3.3.1 ESCOLARIDADE: Ensino médio técnico.\n'
               '3.3.5 REMUNERAÇÃO INICIAL: R$ 2.667,19.')
        role, = self.extract(job)
        self.assertIn('INFORMÁTICA', role['title'])
        self.assertEqual(self.extract('Conteúdo programático\n' + job), [])
        self.assertEqual(self.extract('3.3 CARGO 3: ANALISTA ADMINISTRATIVO\n'
            '3.3.1 ESCOLARIDADE: Informática básica.\n3.3.5 REMUNERAÇÃO INICIAL: R$ 2.667,19.'), [])
        self.assertEqual(self.extract('3.3 CARGO 3: TÉCNICO DE INFORMÁTICA\n'
                                      'Exemplo de questão sem descrição da vaga.'), [])

    def test_wrapped_following_job_cannot_supply_its_regime(self):
        text = ('3.3 CARGO 3: TÉCNICO DE INFORMÁTICA\n'
                '3.3.1 ESCOLARIDADE: Ensino técnico.\n'
                '3.3.5 REMUNERAÇÃO INICIAL: R$ 2.667,19.\n'
                '3.4 CARGO 4:\nASSISTENTE ADMINISTRATIVO\nRegime celetista.')
        role, = self.extract(text)
        self.assertIsNone(role['regime'])
        self.assertNotIn('Regime celetista', role['evidence']['title'][0]['passage'])

    def test_original_cefet_opening_page_yields_its_it_job(self):
        import base64
        import gzip
        import io
        import json
        from pathlib import Path
        from pypdf import PdfReader
        artifact = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cefet-opening-canary.json'
        receipt = json.loads(artifact.read_text())
        pdf = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), receipt['sha256'])
        text = PdfReader(io.BytesIO(pdf)).pages[2].extract_text()
        document = {'url': receipt['requested_url'], 'sha256': receipt['sha256'],
                    'pages': [{'page': 3, 'text': text, 'validation': {'accepted': True}}]}
        reference = {'role_terms': ['Analista', 'Técnico', 'Informática'],
                     'policy': {'generic_role_families': ['Analista', 'Técnico']}}
        roles = extract_role_facts(document, reference, [])
        role, = [item for item in roles if 'INFORMÁTICA' in item['title']]
        self.assertEqual(role['evidence']['title'][0]['page'], 3)
        self.assertIn('3.3 CARGO 3:', role['evidence']['title'][0]['passage'])

    def test_unaccepted_page_cannot_supply_role_facts(self):
        document = self.document('Quadro de vagas\nCargo: Analista de Informática')
        document['pages'][0]['validation']['accepted'] = False
        with self.assertRaises(ValueError):
            extract_role_facts(document, {'role_terms': ['Informática'], 'policy': {'generic_role_families': []}}, [])
