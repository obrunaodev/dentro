"""Exercise the pure role policy with explicitly reviewed synthetic offerings."""
import json
from pathlib import Path
import unittest

from rebuild.catalog.role_matching import (CAREER_IDS, Preference, ReviewedFact, Territory,
                                          it_vocabulary, match_offering)


ROOT = Path(__file__).resolve().parents[2]
MG = Territory('federal', '31')
DF = Territory('federal', '53')
RJ = Territory('federal', '33')
BH = Territory('federal', '31', '3106200')


def fact(offering, field, value, citation='native:1'):
    return ReviewedFact(offering, citation, field, value)


def reviewed(offering, title, *, territory=MG, complete=True, admission='concurso_estatutario'):
    facts = (fact(offering, 'title', title), fact(offering, 'role_table_complete', complete))
    if territory is not None:
        facts += (fact(offering, 'territory', territory),)
    if admission is not None:
        facts += (fact(offering, 'admission', admission),)
    return facts


class RoleMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reference = json.loads((ROOT / 'backend/reference_data/it_research.json').read_bytes())
        cls.vocabulary = it_vocabulary(cls.reference)

    def _match(self, offering, facts, *, careers=('ti',), territories=(MG,)):
        return match_offering(offering, facts, Preference(careers, territories), self.vocabulary)

    def test_approved_eight_groups_and_verified_it_overlap(self):
        matrix = (
            ('policial', 'Perito Criminal', True),
            ('controle_financas', 'Auditor de Controle Externo', True),
            ('fiscal', 'Auditor Fiscal', True),
            ('juridica', 'Procurador', False),
            ('tribunais_mp_apoio', 'Analista judiciário — apoio especializado', True),
            ('bancaria_reguladoras', 'Analista de agência reguladora', True),
            ('administrativa', 'Assistente Administrativo', False),
            ('ti', 'Analista de Sistemas', True),
        )
        self.assertEqual(tuple(group for group, _, _ in matrix), CAREER_IDS)
        for group, title, it in matrix:
            with self.subTest(group=group):
                facts = reviewed('offer', title)
                groups = ('ti',)
                if group != 'ti':
                    facts += (fact('offer', 'career', (group, True), 'review:1'),)
                    groups = (group, 'ti') if it else (group,)
                    if it:
                        facts += (fact('offer', 'specialty', 'tecnologia da informação', 'annex:1'),)
                    else:
                        facts += (fact('offer', 'ti_excluded', True, 'review:table'),)
                outcome = self._match('offer', facts, careers=(group,))
                self.assertEqual(outcome.career_groups, groups)
                self.assertEqual(outcome.it_status, 'confirmed' if it else 'excluded')
                self.assertEqual(outcome.match, 'confirmed')

    def test_federal_workplace_and_career_must_coexist_on_same_offering(self):
        facts = reviewed('mg-admin', 'Assistente Administrativo') + reviewed('df-it', 'Analista de Sistemas', territory=DF)
        facts += (fact('mg-admin', 'ti_excluded', True, 'review:table'),)
        self.assertEqual(self._match('mg-admin', facts).match, 'excluded')
        self.assertEqual(self._match('df-it', facts).match, 'excluded')
        self.assertEqual(self._match('df-it', facts, territories=(MG, DF)).match, 'confirmed')
        self.assertEqual(self._match('df-it', facts, territories=(RJ,)).match, 'excluded')
        offered = reviewed('mg-it', 'Analista de Sistemas', territory=MG)
        self.assertEqual(self._match('mg-it', offered, territories=(MG, DF)).match, 'confirmed')

    def test_territory_preserves_level_and_municipality_precision(self):
        initial = reviewed('offer', 'Analista de Sistemas')
        self.assertEqual(self._match('offer', initial, territories=(BH,)).match, 'unresolved')
        precision = initial + (fact('offer', 'territory', BH, 'annex:municipality'),)
        self.assertEqual(self._match('offer', precision, territories=(BH,)).match, 'confirmed')
        state = Territory('state', '31')
        scoped = reviewed('state-offer', 'Analista de Sistemas', territory=state)
        self.assertEqual(self._match('state-offer', scoped, territories=(state,)).match, 'confirmed')
        self.assertEqual(self._match('state-offer', scoped).match, 'excluded')
        unspecified = reviewed('unknown', 'Analista de Sistemas', territory=None)
        self.assertEqual(self._match('unknown', unspecified).match, 'unresolved')

    def test_linked_late_annex_changes_only_its_exact_offering(self):
        facts = reviewed('role-a-mg', 'Analista', complete=False)
        facts += reviewed('role-a-df', 'Analista', territory=DF, complete=False)
        facts += reviewed('role-b', 'Assistente Administrativo')
        facts += (fact('role-b', 'ti_excluded', True, 'review:table'),)
        ids = ('role-a-mg', 'role-a-df', 'role-b')
        before = {identifier: self._match(identifier, facts, territories=(MG, DF)) for identifier in ids}
        self.assertEqual([before[key].it_status for key in ids], ['unresolved', 'unresolved', 'excluded'])
        facts += (fact(ids[0], 'specialty', 'tecnologia da informação', 'annex:3'),)
        after = {identifier: self._match(identifier, facts, territories=(MG, DF)) for identifier in ids}
        self.assertEqual([key for key in ids if before[key] != after[key]], [ids[0]])
        self.assertEqual(after[ids[0]].match, 'confirmed')

    def test_admission_distinguishes_pss_even_when_the_exact_role_matches(self):
        for admission, expected in (('processo_seletivo_simplificado', 'excluded'),
                                    ('concurso_celetista', 'confirmed'),
                                    ('concurso_estatutario', 'confirmed'),
                                    (None, 'unresolved')):
            with self.subTest(admission=admission):
                facts = reviewed('offer', 'Analista de Sistemas', admission=admission)
                match = self._match('offer', facts)
                self.assertEqual(match.career_match, 'confirmed')
                self.assertEqual(match.admission, expected)
                self.assertEqual(match.match, expected)

    def test_conflicting_cited_claims_stay_unresolved(self):
        cases = (
            (fact('offer', 'territory', DF, 'contradiction:workplace'), 'territorial_match'),
            (fact('offer', 'admission', 'processo_seletivo_simplificado', 'contradiction:admission'), 'admission'),
            (fact('offer', 'title', 'Auxiliar de serviços gerais', 'contradiction:title'), 'it_status'),
            (fact('offer', 'specialty', 'Saúde coletiva', 'contradiction:specialty'), 'it_status'),
        )
        facts = reviewed('offer', 'Analista de Sistemas')
        facts += (fact('offer', 'specialty', 'tecnologia da informação', 'annex:1'),)
        for contrary, field in cases:
            with self.subTest(field=field, value=contrary.value):
                outcome = self._match('offer', facts + (contrary,), territories=(MG, DF))
                self.assertEqual(getattr(outcome, field), 'unresolved')
                self.assertEqual(outcome.match, 'unresolved')

    def test_reviewed_careers_can_overlap_and_signal_conflicts_without_title_guessing(self):
        facts = reviewed('offer', 'Auditor Fiscal')
        self.assertEqual(self._match('offer', facts, careers=('fiscal',)).match, 'unresolved')
        facts += (fact('offer', 'career', ('fiscal', True)), fact('offer', 'career', ('controle_financas', True)))
        self.assertEqual(self._match('offer', facts, careers=('fiscal',)).career_groups, ('controle_financas', 'fiscal'))
        contrary = facts + (fact('offer', 'career', ('fiscal', False), 'competing:review'),)
        self.assertEqual(self._match('offer', contrary, careers=('fiscal',)).match, 'unresolved')
        self.assertEqual(self._match('offer', contrary, careers=('fiscal', 'controle_financas')).match, 'confirmed')
        excluded = facts + (fact('offer', 'career', ('juridica', False)),)
        self.assertEqual(self._match('offer', excluded, careers=('juridica',)).match, 'excluded')

    def test_it_terms_respect_phrase_boundaries_ambiguity_and_incidental_examples(self):
        cases = (
            ('Analista em T.I.', 'confirmed'),
            ('ANALISTA DE INFORMÁTICA — CLASSE A', 'confirmed'),
            ('Analista de Tecnologia da Informação', 'confirmed'),
            ('Agente de supercomputação', 'unresolved'),
            ('Auxiliar de TICs', 'unresolved'),
            ('Gerente de programas de TI', 'unresolved'),
            ('Gerente de programas de TI — classe A', 'unresolved'),
            ('Agente administrativo com informática básica', 'excluded'),
            ('Agente administrativo com informática básica — classe A', 'excluded'),
            ('Analista de suporte computacional', 'confirmed'),
            ('Analista — exceto TI', 'excluded'),
            ('Analista de Informática — exceto TI', 'unresolved'),
        )
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(self._match('offer', reviewed('offer', title)).it_status, expected)
        ambiguous = reviewed('offer', 'Gerente de programas de TI')
        confirmed = ambiguous + (fact('offer', 'specialty', 'segurança da informação', 'annex:2'),)
        self.assertEqual(self._match('offer', confirmed).it_status, 'confirmed')

    def test_unfamiliar_title_needs_separately_reviewed_exclusion(self):
        verified_negative = fact('offer', 'ti_excluded', True, 'review:table')
        for title in ('Agente de supercomputação', 'Auxiliar de TICs', 'Atividade ligada a Programador visual gráfico'):
            with self.subTest(title=title):
                base = reviewed('offer', title)
                self.assertEqual(self._match('offer', base).it_status, 'unresolved')
                self.assertEqual(self._match('offer', base + (verified_negative,)).it_status, 'excluded')
        # A1's syllabus-only control has a reviewed complete administrative offering without TI specialty.
        administrative = reviewed('offer', 'Agente Administrativo')
        administrative += (fact('offer', 'career', ('administrativa', True), 'review:table'), verified_negative)
        self.assertEqual(self._match('offer', administrative).it_status, 'excluded')
        self.assertEqual(self._match('offer', administrative).career_groups, ('administrativa',))

    def test_negative_title_cannot_be_overridden_by_linked_ti_specialty(self):
        examples = self.reference['policy']['excluded_examples']
        for title in ('Analista de Informática — exceto TI',
                      'Analista de Informática — exceto TI — classe A',
                      *(item for item in examples if 'sem especialidade TI' in item)):
            with self.subTest(title=title):
                base = reviewed('offer', title)
                linked_ti = fact('offer', 'specialty', 'tecnologia da informação', 'annex:4')
                self.assertEqual(self._match('offer', base + (linked_ti,)).it_status, 'unresolved')
                self.assertEqual(self._match('offer', base + (linked_ti,)).match, 'unresolved')

    def test_linked_specialty_names_are_exact_and_unfamiliar_prose_needs_review(self):
        base = reviewed('offer', 'Analista')
        verified_negative = fact('offer', 'ti_excluded', True, 'review:ti-negative')
        for specialty in ('Informática básica', 'exceto TI', 'Noções de ciência de dados'):
            with self.subTest(specialty=specialty):
                current = base + (fact('offer', 'specialty', specialty, 'annex:2'),)
                self.assertEqual(self._match('offer', current).it_status, 'unresolved')
                self.assertEqual(self._match('offer', current + (verified_negative,)).it_status, 'excluded')
        specialty = base + (fact('offer', 'specialty', 'T.I.C.', 'annex:2'),)
        self.assertEqual(self._match('offer', specialty).it_status, 'confirmed')
        self.assertEqual(self._match('offer', specialty + (verified_negative,)).it_status, 'unresolved')
        contradictory = reviewed('offer', 'Analista de Sistemas')
        contradictory += (fact('offer', 'specialty', 'exceto TI', 'annex:3'),)
        self.assertEqual(self._match('offer', contradictory).it_status, 'unresolved')

    def test_raw_act_addresses_and_syllabus_are_outside_the_fact_contract(self):
        for field in ('issuer_address', 'banca_address', 'syllabus', 'degree', 'regime'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                fact('offer', field, 'tecnologia da informação')
        with self.assertRaises(ValueError):
            self._match('offer', ({'offering_id': 'offer', 'title': 'Analista de Sistemas'},))
        with self.assertRaises(ValueError):
            fact('offer', 'career', ('ti', True))
        with self.assertRaises(ValueError):
            it_vocabulary({'schema_version': True, 'policy': {}})


if __name__ == '__main__':
    unittest.main()
