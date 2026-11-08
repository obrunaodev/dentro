import hashlib
import unittest

from app.ingestion_events import extract_official_events


class IngestionEventsTest(unittest.TestCase):
    def document(self, text, accepted=True):
        return {'url': 'https://publisher.example.org/ato.pdf', 'sha256': 'a' * 64,
                'pages': [{'page': 7, 'text': text, 'validation': {'accepted': accepted}}]}

    def events(self, text, roles=None):
        return extract_official_events(self.document(text), [] if roles is None else roles, '2026-11-01')

    def test_registration_range_and_final_day_hour_do_not_use_the_opening_as_deadline(self):
        paragraphs = [
            'As inscrições serão realizadas exclusivamente via Internet, no período previsto de 13/10/2026 até 13/11/2026, até às 18h00, no horário de Brasília.',
            'Realização de Inscrição (até as 18h do último dia)              13/10/2026 13/11/2026']
        for text in paragraphs:
            with self.subTest(text=text):
                events = self.events(text)
                self.assertEqual([(event['type'], event['value']) for event in events], [
                    ('registration_opening', '2026-10-13T00:00:00-03:00'),
                    ('registration_deadline', '2026-11-13T18:00:00-03:00')])

    def test_administrative_cargo_choice_does_not_limit_a_registration_period(self):
        text = ('2.1. As inscrições serão realizadas no período de 13/10/2026 até 13/11/2026, até às 18h00.\n\n'
                '2.5. No ato da inscrição, a pessoa candidata deverá optar por qual cargo deseja concorrer.')
        self.assertEqual([event['scope'] for event in self.events(text)], ['all', 'all'])
        limited = 'Cargo: Analista de Sistemas\n\nAs inscrições serão realizadas de 13/10/2026 a 13/11/2026.'
        self.assertTrue(all(event['scope'] != 'all' for event in self.events(limited)))

    def test_only_operative_whole_contest_homologation_finalizes(self):
        finalized = self.events('Homologo o resultado final do concurso publico regido pelo Edital 01/2026.')
        self.assertEqual([event['type'] for event in finalized], ['finalized'])
        for text in ('Resultado final do concurso publico.', 'Homologacao das inscricoes do concurso publico.',
                     'A homologacao do resultado final sera publicada posteriormente.',
                     'Sera homologado o resultado final do concurso publico apos o encerramento dos recursos.'):
            self.assertNotIn('finalized', [event['type'] for event in self.events(text)])

    def test_explicit_whole_competition_act_is_not_limited_by_its_result_list(self):
        text = ('1 - HOMOLOGAR o Concurso Público de provas destinado ao provimento de vagas do Quadro '
                'de Pessoal Permanente do órgão, da carreira de Cargos Técnicos-Administrativos, '
                'nos termos do Edital Geral nº 02/2024, conforme especificado:\n'
                '1.1 TÉCNICO DE TECNOLOGIA DA INFORMAÇÃO - LOTAÇÃO EM BELO HORIZONTE\n'
                '1.2 TÉCNICO DE LABORATÓRIO - QUÍMICA')
        event, = self.events(text)
        self.assertEqual(event['type'], 'finalized')
        self.assertEqual(event['scope'], 'all')
        for limitation in ('exclusivamente para o cargo de Técnico de Tecnologia da Informação, ',
                           'somente para a especialidade de Informática, ',
                           'exceto o cargo de Técnico de Informática, ',
                           'parcialmente, '):
            with self.subTest(limitation=limitation):
                partial = text.replace('nos termos do Edital', limitation + 'nos termos do Edital')
                result, = self.events(partial)
                self.assertNotEqual(result['scope'], 'all')
                after_colon = text.replace('conforme especificado:', 'conforme especificado: ' + limitation)
                result, = self.events(after_colon)
                self.assertNotEqual(result['scope'], 'all')
        partial = text.replace('conforme especificado:', 'conforme especificado: referente ao cargo de Informática.')
        result, = self.events(partial)
        self.assertNotEqual(result['scope'], 'all')

    def test_role_specific_homologation_retains_scope_and_exact_page_hash(self):
        text = 'Homologo o resultado final do concurso publico para o cargo de Analista de Sistemas.'
        roles = [{'id': 'systems', 'title': 'Analista de Sistemas'}, {'id': 'networks', 'title': 'Analista de Redes'}]
        event, = self.events(text, roles)
        self.assertEqual(event['scope'], 'roles')
        self.assertEqual(event['subjects'], ['systems'])
        self.assertEqual(event['evidence'][0]['page'], 7)
        self.assertEqual(event['evidence'][0]['text_sha256'], hashlib.sha256(text.encode()).hexdigest())

    def test_unknown_role_scope_remains_unresolved(self):
        event, = self.events('Homologo o resultado final do concurso publico para o cargo de Analista de Sistemas.')
        self.assertEqual(event['scope'], 'unresolved')

    def test_explicit_block_reference_does_not_finalize_the_whole_edition(self):
        text = 'Homologo o resultado final do concurso publico referente ao bloco 2.'
        event, = self.events(text, [{'id': 'systems', 'title': 'Analista de Sistemas', 'block_id': '2'}])
        self.assertEqual(event['scope'], 'blocks')
        self.assertEqual(event['subjects'], ['2'])
        unknown, = self.events(text)
        self.assertEqual(unknown['scope'], 'unresolved')

    def test_one_page_keeps_homologation_and_schedule_scopes_separate(self):
        text = ('Homologo o resultado final do concurso publico para o cargo de Analista de Sistemas.\n\n'
                'Para o cargo de Analista de Redes, as inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.')
        roles = [{'id': 'systems', 'title': 'Analista de Sistemas'}, {'id': 'networks', 'title': 'Analista de Redes'}]
        events = self.events(text, roles)
        self.assertEqual([(event['type'], event['subjects']) for event in events],
            [('finalized', ['systems']), ('registration_opening', ['networks']), ('registration_deadline', ['networks'])])

    def test_future_conditional_and_negative_reopening_are_not_operative(self):
        self.assertEqual(self.events('Ficam reabertas as inscricoes do concurso publico.')[0]['type'], 'reopening')
        for text in ('Caso necessario podera haver reabertura das inscricoes.',
                     'Nao ficam reabertas as inscricoes do concurso publico.', 'Sera prevista reabertura das inscricoes.'):
            self.assertNotIn('reopening', [event['type'] for event in self.events(text)])

    def test_unaccepted_text_cannot_become_a_lifecycle_fact(self):
        with self.assertRaisesRegex(ValueError, 'accepted physical page'):
            extract_official_events(self.document('Homologo o resultado final do concurso publico.', accepted=False), [], '2026-11-01')

    def test_publication_date_and_registration_values_remain_separate(self):
        events = self.events('As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.')
        self.assertEqual([event['type'] for event in events], ['registration_opening', 'registration_deadline'])
        self.assertEqual({event['published_at'] for event in events}, {'2026-11-01'})
        self.assertTrue(all(event['effective_at'] is None for event in events))

    def test_vacancy_table_header_does_not_restrict_a_general_registration_clause(self):
        text = ('Quadro de cargos e vagas\n| Cargo | Vagas |\n| --- | --- |\n| Analista | 2 |\n'
                'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.')
        events = self.events(text)
        self.assertEqual([event['type'] for event in events], ['registration_opening', 'registration_deadline'])
        self.assertTrue(all(event['scope'] == 'all' for event in events))

    def test_explicit_limited_registration_remains_limited_after_a_table(self):
        text = ('Quadro de cargos e vagas\n| Cargo | Vagas |\n| --- | --- |\n| Analista | 2 |\n'
                'Para o cargo de Analista de Sistemas, as inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.')
        events = self.events(text, [{'id': 'systems', 'title': 'Analista de Sistemas'}])
        self.assertTrue(all(event['scope'] == 'roles' and event['subjects'] == ['systems'] for event in events))

    def test_schedule_table_keeps_registration_separate_from_exemption(self):
        text = ('                     Atividade                                            Datas previstas\n'
                '                                                                         10 a 16/10/2026\n'
                'Período de solicitação de inscrições com isenção de\n'
                '                                                         Das 10 horas do primeiro dia às 18 horas do último\n'
                'taxa de inscrição                                                dia (horário oficial de Brasília/DF)\n'
                '                                                                        10/10 a 4/11/2026\n'
                'Período de solicitação de inscrições                     Das 10 horas do primeiro dia às 18 horas do último\n'
                '                                                                 dia (horário oficial de Brasília/DF)\n'
                'Data final para o pagamento da taxa de inscrição                             6/11/2026')
        events = self.events(text)
        self.assertEqual([(event['type'], event['value']) for event in events], [
            ('registration_opening', '2026-10-10T10:00:00-03:00'),
            ('registration_deadline', '2026-11-04T18:00:00-03:00')])
        self.assertNotIn('isenção', events[0]['evidence'][0]['passage'])
        for altered in (text.replace('10/10 a 4/11/2026', '30/10 a 4/10/2026'),
                        text.replace('Atividade', 'Descrição'),
                        text.replace('Período de solicitação de inscrições                     Das',
                                     'Período de solicitação de inscrições com isenção        Das')):
            self.assertEqual(self.events(altered), [])

    def test_numbered_operative_homologation_requires_unrestricted_act(self):
        text = ('Homologa o resultado do Concurso Público de Provas para o Provimento de vagas '
                'em cargos de nível superior do Tribunal, conforme Edital nº 01/2025.\n\n'
                'Art. 1º Homologar o resultado definitivo do Concurso Público de Provas para '
                'Provimento de cargos de nível superior do Tribunal.')
        events = self.events(text)
        self.assertTrue(events)
        self.assertTrue(all(event['scope'] == 'all' for event in events))
        for addition in (' exclusivamente para o cargo de Analista.', ' apenas para o bloco 2.',
                         ' homologação parcial.', ' exceto a especialidade de informática.',
                         ' referente ao Edital nº 02/2025.'):
            with self.subTest(addition=addition):
                self.assertTrue(all(event['scope'] != 'all' for event in self.events(text + addition)))
        self.assertFalse(any(event['scope'] == 'all' for event in self.events(text.replace('Homologar', 'Será homologar'))))

    def test_passive_final_homologation_and_partial_guards(self):
        text = ('Torna público que o resultado final no concurso público para cadastro de reserva '
                'nos cargos de Analista Judiciário e de Técnico Judiciário fica devidamente homologado nesta data.')
        event, = self.events(text)
        self.assertEqual((event['type'], event['scope']), ('finalized', 'all'))
        for suffix in (' apenas para o cargo de Analista.', ' exclusivamente no bloco 2.',
                       ' parcialmente.', ' exceto a especialidade de sistemas.'):
            event, = self.events(text + suffix)
            self.assertNotEqual(event['scope'], 'all')
        self.assertEqual(self.events(text.replace('fica devidamente homologado', 'será homologado')), [])
        self.assertEqual(self.events(text.replace('fica devidamente homologado', 'não fica homologado')), [])

    def test_past_homologation_of_several_specialties_keeps_role_scope(self):
        text = ('A comissão do concurso público comunica que a diretoria homologou os resultados finais '
                'dos certames para provimento dos cargos nas especialidades de Analista de Sistemas e Arquiteto.')
        roles = [{'id': 'systems', 'title': 'Analista de Sistemas'}, {'id': 'architect', 'title': 'Arquiteto'},
                 {'id': 'other', 'title': 'Bibliotecário'}]
        event, = self.events(text, roles)
        self.assertEqual(event['type'], 'finalized')
        self.assertEqual(event['scope'], 'roles')
        self.assertEqual(set(event['subjects']), {'architect', 'systems'})
        self.assertEqual(self.events(text.replace('homologou os resultados finais', 'não homologou os resultados finais'), roles), [])
        self.assertEqual(self.events(text.replace('homologou os resultados finais', 'homologará os resultados finais'), roles), [])

    def test_role_codes_resolve_only_unique_explicit_specialty_codes(self):
        roles = [{'id': 'a', 'title': 'Analista de Informática 204'},
                 {'id': 'b', 'title': 'Analista de Informática 205'},
                 {'id': 'c', 'title': 'Arquiteto 206'}]
        text = ('O concurso público homologou os resultados finais dos certames para os cargos '
                'nas especialidades de Analista de Informática – Cód. 204 e Analista de Informática – Cód. 205.')
        event, = self.events(text, roles)
        self.assertEqual(event['scope'], 'roles')
        self.assertEqual(event['subjects'], ['a', 'b'])
        duplicate = roles + [{'id': 'd', 'title': 'Outro cargo 204'}]
        event, = self.events(text, duplicate)
        self.assertEqual(event['scope'], 'unresolved')
        event, = self.events(text.replace('Cód. 204', 'nº 204').replace('Cód. 205', 'nº 205'), roles)
        self.assertEqual(event['scope'], 'unresolved')
