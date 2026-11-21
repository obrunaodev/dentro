"""Exercise campus changes, reaffirmations and scope preservation across amendments."""

from unittest import TestCase

from rebuild.listings.dossier_campus import resolve_campus


def _campus(name):
    return f'2.11. Lotação: as vagas oferecidas neste Edital serão lotadas no Instituto Público, no Campus {name}.'


class CampusDossierTests(TestCase):
    def setUp(self):
        self.opening = ['2.1. As atribuições do cargo de Professor de Educação Superior são as estabelecidas em lei.',
                        _campus('Campus Antigo')]
        self.first = ('1ª retificação', ['II – Fica alterada a lotação das vagas. Onde se lê: ' +
                                        _campus('Campus Antigo') + ' Leia-se: ' + _campus('Campus Novo')])
        self.second = ('2ª retificação', ['I – Permanecem integralmente inalterados o Anexo I – Quadro Geral de Vagas, '
                                          'inclusive a lotação no Campus Campus Novo.'])
        self.third = ('3ª retificação', ['I – Fica alterado o prazo de inscrições.\n'
                                          'II – Permanecem inalteradas as demais disposições.'])

    def test_ordered_chain_carries_named_role_to_the_new_city(self):
        self.assertEqual(resolve_campus(self.opening, [self.first, self.second, self.third]),
                         ('Professor de Educação Superior', 'campus novo'))

    def test_chain_holds_missing_revision_or_conflicting_previous_city(self):
        with self.assertRaisesRegex(ValueError, 'sequence'):
            resolve_campus(self.opening, [self.first, self.third])
        with self.assertRaisesRegex(ValueError, 'previous operative'):
            resolve_campus(self.opening, [(self.first[0], [self.first[1][0].replace('Campus Antigo','Outro')])])
        self.assertIsNone(resolve_campus(self.opening[1:], []))

    def test_checked_department_dispatch_retains_the_role(self):
        from rebuild.listings.dossier_campus import resolve_department_places

        self.assertEqual(resolve_department_places(self.opening, [self.first, self.second], 'MG'),
                         ('Professor de Educação Superior', ['campus novo']))

    def test_daily_selects_a_held_department_before_an_unprocessed_directory(self):
        import os
        from uuid import UUID

        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('isolated PostgreSQL test DSN is required')
        import psycopg

        from rebuild.catalog.act_delivery import publish_act
        from rebuild.catalog.test_availability_wire import opening_snapshot
        from rebuild.listings.dossier_department_chain import _due

        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
            first = UUID('10000000-0000-4000-8000-000000000001')
            second = UUID('10000000-0000-4000-8000-000000000002')
            for position, contest in enumerate((first, second), 1):
                opening = opening_snapshot()['acts'][0]
                opening['identity']['identifier'] = str(position)
                opening['facts']['department_index_url'] = 'https://example.gov.br/department/'
                publish_act(db, opening, contest_id=contest)
            db.execute("""INSERT INTO dentro_iaia_signed_dossier_daily(contest_id,generation,state)
                VALUES (%s,1,'held')""", (second,))
            self.assertEqual(_due(db), (second,))
            db.execute("""UPDATE dentro_iaia_department_chain_recheck
                SET next_attempt=now()+interval '1 day' WHERE contest_id=%s""", (second,))
            self.assertEqual(_due(db), (first,))
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_department_chain_recheck').fetchone(),
                             (2,))

    def test_issuer_supplements_stay_scoped_to_the_selected_department_profile(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from rebuild.listings.range_http import issuer_contexts

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'issuers.json'
            path.write_text('{"unrelated.gov.br":{"file":"unused.der"}}')
            self.assertEqual(issuer_contexts(path, {'example.gov.br'}, selected_only=True), {})
            with self.assertRaisesRegex(ValueError, 'configured source hosts'):
                issuer_contexts(path, {'example.gov.br'})

    def test_numbered_department_heading_binds_generic_declaration(self):
        from rebuild.listings.range_department_amendments import _signing_date

        profile = dict(government_heading='Governo do Estado', name='Universidade Estadual Exemplo',
                       heading_alias='UEE')
        page = ('Governo do Estado\nEdital de Concurso Público da Universidade Estadual Exemplo – UEE\n'
                'Departamento de História\nEDITAL Nº 05/2026 – 2ª RETIFICAÇÃO\n'
                'A Reitoria torna pública a retificação do Edital nº 05/2026.\n'
                'Reitoria da Universidade Estadual Exemplo – UEE, em Cidade/MG, aos 3 de maio de 2026.')
        self.assertEqual(_signing_date([page], profile, 'departamento de historia', '5', '2026', '2', 2),
                         '2026-05-03')
        with self.assertRaisesRegex(ValueError, 'identity_unverified'):
            _signing_date([page], profile, 'departamento de historia', '5', '2026', '3', 2)

    def test_consolidation_scope_and_signed_parent(self):
        from rebuild.listings.dossier_vacancy_acts import _operation, _signed

        operation, _, heading, published = _operation(
            'ato complementar - edital 5 - quadro geral de vagas consolidado apos o sorteio publico '
            '- publicado em 2 de setembro de 2026', '5', '2026')
        opening = {'identity':{'identifier':'5/2026'}}
        profile = {'government_heading':'Governo do Estado', 'name':'Universidade Estadual Exemplo'}
        page = ('Governo do Estado\nUniversidade Estadual Exemplo\nDepartamento de História\n'
                'EDITAL Nº 05/2026\nResultado do sorteio público e divulgação do quadro geral de vagas consolidado.\n'
                'A autoridade divulga o Quadro Geral de Vagas Consolidado.\nCidade/MG, 1º de setembro de 2026.')
        self.assertEqual(published, '2026-09-02')
        self.assertEqual(_signed([page], opening, profile, 'departamento de historia', heading, operation),
                         '2026-09-01')
        with self.assertRaisesRegex(ValueError, 'identity'):
            _signed([page.replace('05/2026','06/2026')], opening, profile, 'departamento de historia', heading, operation)
        alias_page = page.replace('Departamento de História','Departamento de Letras e do Teatro')
        self.assertEqual(_signed([alias_page], opening, profile, 'departamento de letras e teatro',
                                 heading, operation), '2026-09-01')

    def test_quota_consolidation_can_leave_the_signed_city_in_force(self):
        from rebuild.listings.dossier_campus import resolve_department_places

        consolidation = ('1/2026 - Ato complementar do quadro de vagas', [
            'O sorteio não altera os códigos, as cargas horárias ou os locais de atuação.'])
        self.assertEqual(resolve_department_places(self.opening, [self.first, consolidation, self.second], 'MG'),
                         ('Professor de Educação Superior', ['campus novo']))

    def test_compact_table_requires_original_codes_and_total(self):
        from rebuild.catalog.workplace_table_proofs import compact_rows

        page = ('ANEXO I – QUADRO GERAL DE VAGAS\n 01  Perfil A\n 02  Perfil B\n'
                'Total  3  0  0  3\nCódigo Nível de ingresso Local de atuação Total de vagas\n'
                '01 VI - Doutor Cidade A/MG 1\n02 IV - Mestre Cidade B/MG 2\nTotal 3')
        expected = {1:('cidade a',1), 2:('cidade b',2)}
        self.assertEqual(compact_rows([page], 'MG'), expected)
        self.assertEqual(compact_rows([page.replace('02  Perfil B','03  Perfil B')],'MG'), {})
        self.assertEqual(compact_rows([page.replace('Total 3','Total 4')],'MG'), {})

    def test_replacement_checks_wrapped_place_and_code_totals(self):
        from rebuild.catalog.workplace_table_proofs import replacement_uniform_rows

        lines = [
            'Fica substituído integralmente o Anexo I pelo Anexo A desta 2ª Retificação, com '
            '2 (duas) vagas distribuídas entre 1 (um) códigos, todos com lotação em Cidade Nova/MG, integralmente.',
            'NOVA REDAÇÃO INTEGRAL DO ANEXO I – QUADRO GERAL DE VAGAS',
            f'{"Código descrição":30}{"Lotação":12}{"Vagas":9}PcD PN AC',
            f'{"":30}Cidade',
            f'{" 01":42}  2',
            f'{"":30}Nova/MG',
            f'{" TOTAL":42}  2',
        ]
        page = '\n'.join(lines)
        self.assertEqual(replacement_uniform_rows([page], 'MG'), {1:('cidade nova',2)})
        self.assertEqual(replacement_uniform_rows([page.replace(lines[-2],lines[-2].replace('Nova/MG','Velha/MG'))], 'MG'), {})

    def test_qualification_rows_reject_an_omitted_or_moved_vacancy(self):
        from rebuild.catalog.workplace_table_proofs import qualification_rows

        header = 'Ficam alteradas a formação acadêmica para os códigos 01 e 02.'
        old = ' 01  Perfil  40 horas  Cidade A/MG  1\n\n 02  Perfil  40 horas  Cidade B/MG  2'
        new = old.replace('Perfil','Qualificação')
        section = f'{header}\nONDE SE LÊ:\n{old}\nLEIA-SE:\n{new}'
        current = {1:('cidade a',1),2:('cidade b',2)}
        self.assertTrue(qualification_rows(section, 'MG', current))
        self.assertFalse(qualification_rows(section.replace(new,new.splitlines()[0]),'MG',current))
        self.assertFalse(qualification_rows(section.replace(new,new.replace('Cidade B','Cidade C')),'MG',current))

    def test_campus_only_column_rejects_another_city_or_incorrect_total(self):
        from rebuild.catalog.workplace_table_proofs import campus_column_rows

        before = [
            'ANEXO I – QUADRO GERAL DE VAGAS',
            f'{"Código Perfil Carga":40}{"Local de":16}{"Total":8}Vagas',
            f'{" 01  Perfil 40":40}{"Cidade Nova":16}{"2":8}0',
            f'{" 02  Perfil 40":40}{"Cidade Nova":16}{"1":8}0',
            'Total  3  0  0  3',
        ]
        page = '\n'.join(before)
        self.assertEqual(campus_column_rows([page], 'cidade nova'), {1:('cidade nova',2),2:('cidade nova',1)})
        self.assertEqual(campus_column_rows([page.replace('Cidade Nova','Cidade Velha')], 'cidade nova'), {})
        self.assertEqual(campus_column_rows([page.replace('Total  3','Total  4')], 'cidade nova'), {})

    def test_explicitly_retired_code_does_not_require_renumbering(self):
        from rebuild.catalog.workplace_original import vacancy_rows

        page = ('ANEXO I – QUADRO GERAL DE VAGAS\n'
                'Código Cargo    Carga       Local de      Total\n'
                '02  Perfil  40 horas  Cidade A/MG  2\n\n'
                '03  Perfil  40 horas  Cidade B/MG  1\n\n'
                'Total    3    0    0    3')
        self.assertEqual(vacancy_rows([page], 'MG', replacement=True), {})
        self.assertEqual(vacancy_rows([page], 'MG', replacement=True, expected_codes=[2,3]),
                         {2:('cidade a',2),3:('cidade b',1)})
        self.assertEqual(vacancy_rows([page], 'MG', replacement=True, expected_codes=[1,2,3]), {})

    def test_annulment_accepts_signed_infinitive_clause_and_rejects_wrong_scope(self):
        from rebuild.listings.dossier_vacancy_acts import _operation, _signed

        operation, _, heading, _ = _operation(
            'ato administrativo de anulacao de sorteio de vagas - edital 5 - publicado em 2 de maio de 2026',
            '5','2026')
        opening = {'identity':{'identifier':'5/2026'}}
        profile = {'government_heading':'Governo do Estado', 'name':'Universidade Estadual Exemplo'}
        page = ('Governo do Estado\nUniversidade Estadual Exemplo\nDepartamento de História\n'
                'EDITAL Nº 05/2026\nATO ADMINISTRATIVO DE ANULAÇÃO DO SORTEIO PÚBLICO\n'
                'Art. 1º ANULAR o resultado consolidado do sorteio público realizado ontem.\n'
                'Cidade/MG, 1º de maio de 2026.')
        self.assertEqual(_signed([page], opening, profile, 'departamento de historia', heading, operation),
                         '2026-05-01')
        with self.assertRaisesRegex(ValueError, 'operative'):
            _signed([page.replace('resultado consolidado do sorteio público','edital')],
                    opening,profile,'departamento de historia',heading,operation)
