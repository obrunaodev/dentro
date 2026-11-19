"""Exercise exact coverage, pending roles and mismatched source annexes."""
from unittest import TestCase

from rebuild.listings.collective_homologation import reconcile


OPENING = 'Edital Instituto nº 87/2025\nAnexo I, que contempla o Bloco Temático 1'
ALLOCATION = '''(B1-01-A) - Agência de Dados
Cargo: Analista
(B1-02-A) - Instituto de Pesquisa
Cargo: Técnico
'''
GENERAL = '''EDITAL Nº 92, DE 13 DE MARÇO DE 2026
Nos termos do Edital Instituto nº 87/2025.
3. Fica homologado o Resultado Definitivo da Classificação Final para os
cargos/especialidades que não possuem fases ou etapa ainda não concluídas.
3.1. Serão homologados após a conclusão da etapa os seguintes cargos, indicados por seus respectivos códigos:
a) Fase 2: B1-02-A.
4. Este Edital entra em vigor.
'''
ANNEX = '''RESULTADO DEFINITIVO DA CLASSIFICAÇÃO FINAL
ANEXO I DO EDITAL Nº 92, DE 13 DE MARÇO DE 2026
(B1-01-A) Analista
(B1-02-A) Técnico
'''
SCOPED = '''Nos termos do Edital Instituto nº 87/2025, homologa o resultado final dos cargos submetidos à fase 2.
1. Disposições.
2. São submetidos às referidas fases e etapa, os seguintes cargos:
a) Fase 2: B1-02-
A.
3. Resultados.
(B1-02-A) Técnico
'''


class ReconcileTests(TestCase):
    def test_full_coverage_requires_later_proof_for_the_deferred_role(self):
        report = reconcile(OPENING,{1:ALLOCATION},GENERAL,{1:ANNEX},SCOPED)
        self.assertTrue(report['parent_finalized'])
        self.assertEqual(report['organs']['Agência de Dados'][0]['homologation'],'general')
        self.assertEqual(report['organs']['Instituto de Pesquisa'][0]['homologation'],'scoped')
        partial = reconcile(OPENING,{1:ALLOCATION},GENERAL,{1:ANNEX},SCOPED.replace('(B1-02-A) Técnico',''))
        self.assertFalse(partial['parent_finalized'])
        self.assertIn('role_homologation_unverified:B1-02-A',partial['gaps'])

    def test_each_scoped_result_must_own_the_code_it_declares(self):
        third = '(B1-02-B) - Instituto de Pesquisa\nCargo: Analista'
        allocations = ALLOCATION + third
        general = GENERAL.replace('B1-02-A.', 'B1-02-A; B1-02-B.')
        other = SCOPED.replace('B1-02-\nA.','B1-02-B.').replace('(B1-02-A) Técnico','(B1-02-B) Analista')
        reports = reconcile(OPENING,{1:allocations},general,{1:ANNEX},[SCOPED,other])
        self.assertTrue(reports['parent_finalized'])
        misplaced = SCOPED.replace('(B1-02-A) Técnico','(B1-02-B) Técnico')
        reports = reconcile(OPENING,{1:allocations},general,{1:ANNEX},[misplaced,other])
        self.assertFalse(reports['parent_finalized'])
        self.assertIn('role_homologation_unverified:B1-02-A',reports['gaps'])

    def test_table_allocations_survive_missing_detail_and_keep_org_boundaries(self):
        table = ("B1-01 – Agência de Dados\nCÓD  CARGOS  ESPECIALIDADE\n"
                 "B1-01- A    Analista    Dados    2  0  2\n"
                 "B1-02 – Instituto de Pesquisa\nCÓD  CARGOS  ESPECIALIDADE\n"
                 "B1-02-A    Técnico    Geral    2  0  2\nDETALHAMENTO DE CARGOS, REQUISITOS\n"
                 "(B1-02-A) - Instituto de Pesquisa\nCargo: Técnico")
        outcome = reconcile(OPENING,{1:table},GENERAL,{1:ANNEX},SCOPED)
        self.assertTrue(outcome['parent_finalized'])
        self.assertEqual(outcome['organs']['Agência de Dados'][0],
                         {'code':'B1-01-A','role':'Analista','homologation':'general'})

    def test_wrong_block_detail_recovers_only_from_two_matching_opening_anchors(self):
        added = ("B2-01 – Instituto de Pesquisa\nCÓD  CARGOS  ESPECIALIDADE\n"
                 "B2-01-A    Técnico    Geral    2  0  2\nDETALHAMENTO DE CARGOS, REQUISITOS\n"
                 "Bloco Temático 2 – (B2-01) – Instituto de Pesquisa\n"
                 "(B1-01-A) - Instituto de Pesquisa\nCargo: Técnico")
        opening = OPENING + '\nAnexo II, que contempla o Bloco Temático 2'
        annex2 = 'RESULTADO DEFINITIVO DA CLASSIFICAÇÃO FINAL\nANEXO II DO EDITAL Nº 92, DE 13 DE MARÇO DE 2026\n(B2-01-A) Técnico'
        report = reconcile(opening,{1:ALLOCATION,2:added},GENERAL,{1:ANNEX,2:annex2},SCOPED)
        self.assertTrue(report['parent_finalized'])
        wrong = added.replace('(B2-01) – Instituto de Pesquisa','(B2-02) – Instituto de Pesquisa')
        report = reconcile(opening,{1:ALLOCATION,2:wrong},GENERAL,{1:ANNEX,2:annex2},SCOPED)
        self.assertIn('opening_role_ownership_conflict:B1-01-A',report['gaps'])
        self.assertFalse(report['parent_finalized'])

    def test_parent_remains_open_after_only_one_of_two_missing_allocations_is_verified(self):
        opening = ALLOCATION + '(B1-02-B) - Instituto de Pesquisa\nCargo: Analista'
        latest = 'RESULTADO DEFINITIVO DA CLASSIFICAÇÃO FINAL\nANEXO I DO EDITAL Nº 92, DE 13 DE MARÇO DE 2026'
        pending = reconcile(OPENING,{1:opening},GENERAL,{1:latest+'\n(B1-01-A) Analista'},SCOPED)
        self.assertFalse(pending['parent_finalized'])
        self.assertEqual(pending['gaps'],['role_homologation_unverified:B1-02-B'])
        complete = reconcile(OPENING,{1:opening},GENERAL,{1:ANNEX+'(B1-02-B) Analista\n'},SCOPED)
        self.assertTrue(complete['parent_finalized'])

    def test_preliminary_annex_with_a_matching_role_and_number_is_not_final_evidence(self):
        for caption in ('RESULTADO PRELIMINAR DA CLASSIFICAÇÃO FINAL', 'NOMEAÇÃO DE CANDIDATOS'):
            annex = ANNEX.replace('RESULTADO DEFINITIVO DA CLASSIFICAÇÃO FINAL',caption)
            result = reconcile(OPENING,{1:ALLOCATION},GENERAL,{1:annex},SCOPED)
            self.assertFalse(result['parent_finalized'])
            self.assertIn('general_result_annex_final_status_unverified:1',result['gaps'])
            self.assertIsNone(result['organs']['Agência de Dados'][0]['homologation'])

    def test_wrong_heading_missing_annex_and_ambiguous_owner_keep_parent_open(self):
        foreign = reconcile(OPENING,{1:ALLOCATION},GENERAL,{1:ANNEX.replace('Nº 92','Nº 99')},SCOPED)
        self.assertIn('general_result_annex_identity_unverified:1',foreign['gaps'])
        self.assertFalse(foreign['parent_finalized'])
        wrong = reconcile(OPENING,{1:ALLOCATION + '(B1-02-A) - Outro órgão\n'},GENERAL,{},SCOPED)
        self.assertFalse(wrong['parent_finalized'])
        self.assertIn('opening_role_ownership_conflict:B1-02-A',wrong['gaps'])
        self.assertIn('general_result_block_missing:1',wrong['gaps'])
        with self.assertRaisesRegex(ValueError, 'exact opening'):
            reconcile(OPENING,{1:ALLOCATION},GENERAL,{1:ANNEX},SCOPED.replace('Instituto nº','Fundação nº'))
