from unittest import TestCase

from rebuild.listings.collective_workplaces import catalog_witnesses, reconcile_workplaces


class CollectiveWorkplaceTests(TestCase):
    def test_matches_current_code_role_and_city_without_using_exam_location(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = '''(B1-01-A) - Agência Exemplo
Cargo: Analista
Especialidade: Tecnologia da Informação
Local de exercício: Cidade Nova – MG ou Cidade Sul/MG

(B1-01-B) - Agência Exemplo
Cargo: Analista
Especialidade: Auditoria
Local de exercício: Administração Central – Cidade Nova – MG

(B1-01-C) - Agência Exemplo
Cargo: Analista
Local de prova: Cidade Sul/MG
Local de exercício: Cidade Nova – MG ou nos Estados
'''
        geography = [('3100001','Cidade Nova','MG'), ('3100002','Cidade Sul','MG')]
        rows, held, gaps = reconcile_workplaces(opening,{1:annex},geography)
        self.assertEqual(gaps, [])
        self.assertEqual(held, ['B1-01-C'])
        self.assertEqual([(row['city'],row['it']) for row in rows['B1-01-A']],
                         [('3100001',True), ('3100002',True)])
        self.assertEqual([(row['city'],row['it']) for row in rows['B1-01-B']], [('3100001',False)])
        self.assertEqual(len(catalog_witnesses({**rows,'B1-01-D':rows['B1-01-A']})), 3)

    def test_holds_conflicting_location_and_ambiguous_ibge_name(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = '''(B1-01-A) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Nova – MG
Local de exercício: Cidade Sul – MG
(B1-01-B) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Nova – MG
'''
        rows, held, _ = reconcile_workplaces(opening,{1:annex},
            [('3100001','Cidade Nova','MG'),('3100002','Cidade Nova','MG')])
        self.assertEqual(rows, {})
        self.assertEqual(held, ['B1-01-A','B1-01-B'])

    def test_selects_only_one_latest_opening_annex_and_excludes_results(self):
        from rebuild.listings.collective_workplaces import select_annexes

        class Listing:
            def __init__(self, rows):
                self.captions = rows

            def rows(self, _):
                return [{'chrome':False,'caption':caption,'href':href,'date':'2025-06-30'}
                        for caption, href in self.captions]

        event = 'https://banca.gov.br/concurso'
        latest = 'Anexo I – Bloco Temático 1: Geral (retificado em 21/11/2025)'
        records = [('Anexo I – Bloco Temático 1: Geral','/opening.pdf'),
                   ('Resultado final – Anexo I – Bloco Temático 1','/results.pdf'),
                   (latest,'/current.pdf')]
        self.assertEqual(select_annexes(Listing(records),event,[1]), {1:'https://banca.gov.br/current.pdf'})
        with self.assertRaisesRegex(ValueError, 'Conflicting official annexes'):
            select_annexes(Listing([*records,(latest,'/conflict.pdf')]),event,[1])
        with self.assertRaisesRegex(ValueError, 'coverage is incomplete'):
            select_annexes(Listing(records),event,[1,2])


    def test_reads_wrapped_plural_places_and_padded_vacancy_codes(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = """(B1-01- A) - Agência Exemplo
Cargo: Analista de Sistemas
Locais de exercício: Cidade Nova –
    MG ou Cidade Sul-MG
(B1-01- B) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Nova-MG Cidade Sul-MG
(B1-01-C) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Nova – CN
(B1-01-D) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Nova – SP
(B1-01-E) - Agência Exemplo
Cargo: Analista
Locais de exercício: Cidade Nova – MG e Cidade de Cidade Sul-MG
"""
        geography = [('3100001','Cidade Nova','MG'), ('3100002','Cidade Sul','MG'),
                     ('3500001','Outra Cidade','SP')]
        rows, held, gaps = reconcile_workplaces(opening,{1:annex},geography)
        self.assertEqual(gaps, [])
        self.assertEqual(held, ['B1-01-D'])
        self.assertEqual({code:[row['city'] for row in result] for code,result in rows.items()}, {
            'B1-01-A':['3100001','3100002'], 'B1-01-B':['3100001','3100002'], 'B1-01-C':['3100001'],
            'B1-01-E':['3100001','3100002']})


    def test_corroboration_resolves_city_without_uf_only_for_exact_code(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = """(B1-01-A) - Agência Exemplo
Cargo: Analista
Locais de exercício: Cidade Nova-MG (5 vagas) e Cidade Sul (2 vagas)
(B1-01-B) - Agência Exemplo
Cargo: Analista
Local de exercício: Cidade Sul
"""
        geography = [('3100001','Cidade Nova','MG'), ('3100002','Cidade Sul','MG')]
        rows, held, _ = reconcile_workplaces(opening, {1:annex}, geography,
            corroborated_cities={'B1-01-A':{'cidade sul':'MG'}})
        self.assertEqual(held, ['B1-01-B'])
        self.assertEqual([row['city'] for row in rows['B1-01-A']], ['3100001','3100002'])

    def test_keeps_undistributed_workplaces_pending_and_uses_verified_aliases(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = """(B1-01-A) - Museu Exemplo
Cargo: Museólogo
Locais de exercício: Bairro Antigo/RJ,
    Cidade Nova/RJ e Cidade Sul/RJ
(B1-01-B) - Ministério Exemplo
Cargo: Engenheiro
Local de exercício: 1 vaga em cada estado, perfazendo o total de 26. As vagas restantes, total 34, lotadas em Cidade Nova-
    RJ.
(B1-01-C) - Ministério Exemplo
Cargo: Engenheiro
Local de exercício: Cidade Nova – RJ ou nos Estados.
"""
        geography = [('3300001','Cidade Nova','RJ'), ('3300002','Cidade Sul','RJ'),
                     ('3300003','Cidade do Museu','RJ')]
        rows, held, gaps = reconcile_workplaces(opening,{1:annex},geography,
            corroborated_cities={'B1-01-A':{'bairro antigo/rj':('Cidade do Museu','RJ')}})
        self.assertEqual(gaps, [])
        self.assertEqual(held, ['B1-01-B','B1-01-C'])
        self.assertEqual([row['city'] for row in rows['B1-01-A']], ['3300001','3300002','3300003'])
        self.assertEqual([row['city'] for row in rows['B1-01-B']], ['3300001'])
        self.assertNotIn('B1-01-C', rows)
        display_rows = {'B1-01-A':[{**rows['B1-01-A'][0], 'title':'B1-01-A — Museólogo — Acervo'}]}
        self.assertEqual(catalog_witnesses(display_rows, compact_titles=True)[0]['title'],
                         'B1-01-A — Museólogo')
        self.assertTrue(display_rows['B1-01-A'][0]['title'].endswith(' — Acervo'))

    def test_requires_complete_official_capital_index_for_explicit_capitals_clause(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = """(B1-01-A) - Ministério Exemplo
Cargo: Analista
Local de exercício: Cidade Nova-MG e em todas as capitais das Unidades da Federação.
(B1-01-B) - Ministério Exemplo
Cargo: Analista
Local de exercício: Cidade Nova-MG ou nos Estados.
"""
        geography = [('3100001','Cidade Nova','MG'),('3300001','Capital Sul','RJ'),
                     ('3300002','Outra Cidade','RJ')]
        rows, held, _ = reconcile_workplaces(opening,{1:annex},geography,
            capitals={'MG':'Cidade Nova','RJ':'Capital Sul'})
        self.assertEqual(held, ['B1-01-B'])
        self.assertEqual([r['city'] for r in rows['B1-01-A']], ['3100001','3300001'])
        self.assertEqual(catalog_witnesses(rows,codes_only=True)[0]['title'], 'B1-01-A')
        self.assertEqual(reconcile_workplaces(opening,{1:annex},geography,
            capitals={'MG':'Cidade Nova'})[0], {})

    def test_regional_rows_are_specific_to_the_role_and_keep_the_code_partial(self):
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = """(B1-01-A) - Agência Exemplo
Cargo: Analista
Especialidade: Serviço Social
Local de exercício: Unidades vinculadas à Superintendência Regional Norte/Centro-Oeste
(B1-01-B) - Agência Exemplo
Cargo: Analista
Especialidade: Fisioterapia
Local de exercício: Unidades vinculadas à Superintendência Regional Norte/Centro-Oeste
"""
        geography = [('3100001','Cidade Nova','MG'),('3100002','Cidade Sul','MG')]
        choices = [
            ('Agência Exemplo','Analista','Serviço Social','Norte / Centro Oeste','Cidade Nova','MG'),
            ('Outra Agência','Analista','Fisioterapia','Norte/Centro-Oeste','Cidade Sul','MG'),
            ('Agência Exemplo','Analista','Fisioterapia','Nordeste','Cidade Sul','MG'),
        ]
        rows, held, gaps = reconcile_workplaces(opening,{1:annex},geography,regional_choices=choices)
        self.assertEqual(gaps, [])
        self.assertEqual(held, ['B1-01-A','B1-01-B'])
        self.assertEqual(list(rows), ['B1-01-A'])
        self.assertEqual([r['city'] for r in rows['B1-01-A']], ['3100001'])
        self.assertEqual((rows['B1-01-A'][0]['specialty'],rows['B1-01-A'][0]['region']),
                         ('Serviço Social','norte/centro-oeste'))

    def test_same_region_agency_homonym_stays_held_after_appointment_replay(self):
        from rebuild.listings.collective_choice_annex import exact_agency_cities

        issuer = 'Instituto Exemplo'
        opening = 'Anexo I, que contempla o bloco temático 1'
        annex = f"""(B1-01-A) - {issuer}
Cargo: Analista
Especialidade: Serviço Social
Local de exercício: Unidades vinculadas à Superintendência Regional Nordeste
"""
        geography = [('2100001', 'Cidade Igual', 'MA'), ('2500001', 'Cidade Igual', 'PB')]
        directory = [('Nordeste', 'Cidade Igual', 'Cidade Igual', uf) for uf in ('MA', 'PB')]
        directory += [('Nordeste', 'Cidade Igual - Unidade Sede', 'Cidade Igual', 'MA')]
        ambiguous = ('Analista', 'Serviço Social', 'Nordeste', 'Cidade Igual')
        different_scope = [
            ('Analista', 'Fisioterapia', 'Nordeste', 'Cidade Igual - Unidade Sede'),
            ('Analista', 'Serviço Social', 'Sul', 'Cidade Igual - Unidade Sede'),
        ]
        units = [ambiguous, ambiguous, *different_scope]
        choices = exact_agency_cities(issuer, units, geography, directory=directory)
        self.assertEqual(reconcile_workplaces(opening, {1: annex}, geography,
                                             regional_choices=choices), ({}, ['B1-01-A'], []))
        exact = (*ambiguous[:3], 'Cidade Igual - Unidade Sede')
        choices = exact_agency_cities(issuer, [*units, exact, exact], geography, directory=directory)
        rows, held, gaps = reconcile_workplaces(opening, {1: annex}, geography, regional_choices=choices)
        self.assertEqual((held, gaps), (['B1-01-A'], []))
        self.assertEqual([(r['city'], r['specialty'], r['region']) for r in rows['B1-01-A']],
                         [('2100001', 'Serviço Social', 'nordeste')])
