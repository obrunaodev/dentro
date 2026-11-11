"""Bounded heading recognition without institution-specific parser branches."""
import unittest
from app.ingestion_acts import advance_acts
from test_page_validation_official_recipe import BOUNDARY, page


class MultilineActsTest(unittest.TestCase):
    def setUp(self):
        self.rule = {**BOUNDARY, 'heading_start_pattern': r'^(?:EDITAL|PORTARIA) ',
                     'section_end_pattern': r'^NOVA SECAO$', 'heading_max_lines': 3,
                     'issuer_pattern': r'^ORGAO: (?P<issuer>.+)$'}

    def parse(self, texts, at_end=True, cursor=None):
        return advance_acts(cursor or {'open': None}, texts, self.rule, at_end=at_end)

    def test_split_heading_retains_exact_locations_and_ignores_header(self):
        first = self.parse([page(21, 'Auditoria\nEDITAL 01/')], False)
        result = self.parse([page(22, 'JORNAL OFICIAL\n2025 - Instituto A\nConcurso publico\nNOVA SECAO\nOutro assunto')], cursor=first['cursor'])
        act = result['acts'][0]
        self.assertTrue(act['boundary_confirmed'])
        self.assertEqual(act['start']['page'], 21)
        self.assertEqual(act['start']['line'], 2)
        self.assertEqual(act['end']['line'], 3)
        self.assertEqual(set(act['page_evidence']), {'21', '22'})
        self.assertNotIn('Auditoria', act['excerpt'])
        self.assertNotIn('NOVA SECAO', act['excerpt'])
        self.assertNotIn('Outro assunto', act['excerpt'])

    def test_same_issuer_is_allowed_but_different_issuer_is_not(self):
        for issuer, confirmed in [('Instituto A', True), ('Instituto B', False)]:
            with self.subTest(issuer=issuer):
                act = self.parse([page(1, 'EDITAL 02/2026 - Instituto A\nORGAO: '+issuer+'\nConcurso publico')])['acts'][0]
                self.assertEqual(act['boundary_confirmed'], confirmed)

    def test_unreadable_or_skipped_page_cannot_bridge_heading(self):
        for continuation in [[page(2, '', False), page(3, '2025 - Instituto A')], [page(3, '2025 - Instituto A')], [page(1, '2025 - Instituto A')]]:
            with self.subTest(continuation=continuation):
                first = self.parse([page(1, 'EDITAL 01/')], False)
                result = self.parse(continuation, cursor=first['cursor'])
                self.assertFalse(any(act['boundary_confirmed'] for act in result['acts']))
                self.assertTrue(result['gaps'])

    def test_incomplete_and_oversized_heading_stay_unresolved(self):
        for text, reason in [('EDITAL 01/', 'incomplete_heading'),
                             ('EDITAL 01/\na\nb\nc', 'heading_limit'),
                             ('EDITAL '+ 'x'*4100, 'heading_limit')]:
            with self.subTest(reason=reason):
                result = self.parse([page(1, text)])
                self.assertEqual(result['acts'][0]['reason'], reason)
                self.assertFalse(result['acts'][0]['boundary_confirmed'])

    def test_new_heading_does_not_swallow_an_incomplete_one(self):
        result = self.parse([page(1, 'EDITAL 01/\nEDITAL 02/2026 - Instituto B\nConcurso publico')])
        self.assertEqual(result['acts'][0]['reason'], 'conflicting_heading')
        self.assertTrue(result['acts'][1]['boundary_confirmed'])
        self.assertEqual(result['acts'][1]['native_id'], '02/2026')

    def test_pending_recipe_cannot_change_between_batches(self):
        first = self.parse([page(1, 'EDITAL 01/')], False)
        with self.assertRaisesRegex(ValueError, 'recipe changed'):
            advance_acts(first['cursor'], [page(2, '2025 - Instituto A')], BOUNDARY, True)

    def test_external_section_boundary_retains_separate_dependency(self):
        result = self.parse([page(1, 'EDITAL 01/2025 - Instituto A\nConcurso publico'), page(2, 'NOVA SECAO\nOutro assunto')])
        self.assertTrue(result['acts'][0]['boundary_confirmed'])
        self.assertEqual(result['acts'][0]['end']['page'],1)
        self.assertEqual(result['acts'][0]['closing_evidence']['locator']['page'],2)
        self.assertEqual(result['acts'][0]['reason'], 'section_end')

    def test_configured_identity_keeps_year_and_date_context(self):
        self.rule['start_pattern'] = r'^EDITAL (?P<id>\d+) - (?P<issuer>Instituto [AB]), DE (?P<date>\d+ DE SETEMBRO DE (?P<year>\d{4}))$'
        self.rule['identity_template'] = '{id}/{year}'
        self.rule['heading_max_lines'] = 6
        result = self.parse([page(1, 'EDITAL 1 - Instituto A, DE 8 DE\nSETEMBRO DE 2025\nConcurso publico')])
        self.assertEqual(result['acts'][0]['native_id'], '1/2025')
        self.assertTrue(result['acts'][0]['boundary_confirmed'])

    def test_same_number_in_different_years_keeps_distinct_units(self):
        result = self.parse([page(1, 'EDITAL 1/2025 - Instituto A\nConcurso publico\nEDITAL 1/2026 - Instituto A\nConcurso publico')])
        acts = result['acts']
        self.assertEqual([act['native_id'] for act in acts], ['1/2025', '1/2026'])
        self.assertNotEqual(acts[0]['unit_key'], acts[1]['unit_key'])
        self.assertTrue(all(act['boundary_confirmed'] for act in acts))

    def test_configuration_rejects_unsafe_buffers_and_identity_templates(self):
        import json
        from collectors.registry import validate_source
        from test_page_validation_official_recipe import MANIFEST
        for change in [{'heading_max_lines': 100}, {'heading_max_lines': True},
                       {'identity_template': '{id.__class__}'}, {'identity_template': '{missing}'},
                       {'identity_template': '{id!r}'}, {'identity_template': '{id:>20}'}]:
            with self.subTest(change=change):
                source = json.loads(MANIFEST.read_text())['candidate_source']
                source['config']['act_boundary'] = {**self.rule, **change}
                with self.assertRaises(ValueError):
                    validate_source(source)

    def test_original_heading_recipe_and_next_section_are_data_driven(self):
        import json
        from test_page_validation_official_recipe import MANIFEST
        from collectors.registry import validate_source
        recipe = json.loads(MANIFEST.with_name('page-validation-v10-b3-reader.json').read_text())
        source = json.loads(MANIFEST.read_text())['candidate_source']
        source['config']['act_boundary'] = recipe['act_boundary']
        validate_source(source)
        heading = ('TRIBUNAL DE CONTAS DO ESTADO DE\nMINAS GERAIS (TCE/MG)\n'
                   'CONCURSO PÚBLICO PARA O\nPROVIMENTO DE VAGAS EM CARGOS\n'
                   'DE NÍVEL SUPERIOR\nEDITAL Nº1- TCE/MG, DE 8 DE\nSETEMBRO DE 2025')
        # This tests segmentation only; fixture acceptance is not an original-PDF quality receipt.
        first = advance_acts({'open': None}, [page(22, 'Auditoria de outro orgao\n'+heading)], recipe['act_boundary'])
        for start in range(23, 62, 8):
            first = advance_acts(first['cursor'], [page(number, 'Continuation du texte') for number in range(start, min(start+8, 62))], recipe['act_boundary'])
        result = advance_acts(first['cursor'], [page(62, 'Ver Anexo: Anexos do Edital do Concurso Público 01/2025\nSecretaria-Geral da Presidência\nCoordenadoria de Protocolo e Triagem')], recipe['act_boundary'], True)
        act = result['acts'][0]
        self.assertEqual(act['native_id'], '1/2025')
        self.assertTrue(act['boundary_confirmed'])
        self.assertNotIn('Auditoria', act['excerpt'])
        self.assertNotIn('Coordenadoria', act['excerpt'])
        self.assertEqual(act['end']['line'], 1)
        self.assertFalse(recipe['reader_ready'])

    def test_unverified_next_heading_cannot_confirm_preceding_act(self):
        result=self.parse([page(1,'EDITAL 1/2025 - Instituto A\nConcurso publico\nEDITAL 2/')])
        prior=next(act for act in result['acts'] if act.get('native_id')=='1/2025')
        self.assertFalse(prior['boundary_confirmed'])
        self.assertEqual(prior['reason'],'unverified_next_heading')

    def test_cross_page_next_heading_keeps_all_dependency_pages(self):
        first=self.parse([page(1,'EDITAL 1/2025 - Instituto A\nConcurso publico\nEDITAL 2/')],False)
        result=self.parse([page(2,'2026 - Instituto B\nConcurso publico')],cursor=first['cursor'])
        prior=result['acts'][0]
        self.assertTrue(prior['boundary_confirmed'])
        self.assertEqual(prior['end']['page'],1)
        self.assertEqual(set(prior['closing_evidence']['supporting_pages']),{'1','2'})
