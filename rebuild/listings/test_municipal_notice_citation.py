"""Regression tests for cited parent identity versus publication issuer."""

from unittest import TestCase

from rebuild.listings.municipal_notice_citation import opening_citation


class OpeningCitationTests(TestCase):
    def test_distinct_heading_orders_retain_the_same_opening(self):
        for subtitle in ('EDITAL SEOB Nº 001/2032', 'SEOB – EDITAL N.º 1/2032'):
            with self.subTest(subtitle=subtitle):
                title = f'CONCURSO PÚBLICO – {subtitle} – ATO DE NOMEAÇÃO – CONVOCAÇÃO PARA POSSE'
                self.assertEqual(opening_citation(title), {
                    'issuer_alias': 'seob', 'number': 1, 'year': 2032, 'notice_kind': 'appointment',
                })

    def test_unqualified_or_conflicting_titles_have_no_parent(self):
        for title in (
            'CONCURSO PÚBLICO – EDITAL Nº 07/2032 – ATO DE REVOGAÇÃO',
            'CONCURSO PÚBLICO – SEOB – EDITAL SMS Nº 07/2032 – ATO DE REVOGAÇÃO',
            'CONCURSO PÚBLICO – EDITAL SMS Nº 07/2032 – HOMOLOGAÇÃO',
            'PROCESSO SELETIVO SIMPLIFICADO – EDITAL SMS Nº 07/2032 – ATO DE REVOGAÇÃO',
            'CONCURSO PÚBLICO – EDITAL SMS Nº 07/2032 – ATO DE REVOGAÇÃO – EDITAL 08/2032',
        ):
            with self.subTest(title=title):
                self.assertIsNone(opening_citation(title))
