"""Check that backfill accepts only explicit opening-wide assignments."""

from unittest import TestCase

from rebuild.catalog.workplace_backfill import annex_cities, campus_city


class CampusCityTests(TestCase):
    def test_explicit_campus_crosses_page_and_layout_breaks(self):
        self.assertEqual(campus_city([
            '2.9. Lotação: as vagas ofertadas neste Edital serão lotadas na Universidade\n',
            'do Interior, no Campus de São João del-Rei.',
        ]), 'sao joao del-rei')

    def test_addresses_annex_references_and_nonexclusive_locations_stay_unknown(self):
        for snippet in (
            '3.1. As provas serão realizadas no Campus de Sabará.',
            '2.11. Lotação: as vagas oferecidas neste Edital serão lotadas na Universidade, conforme Anexo I.',
            '2.11. Lotação: as vagas oferecidas neste Edital serão lotadas na Universidade, no Campus de Sabará ou Congonhas.',
        ):
            with self.subTest(snippet=snippet):
                self.assertIsNone(campus_city([snippet]))

    def test_conflicting_operative_locations_stay_unknown(self):
        clause = '2.11. Lotação: as vagas oferecidas neste Edital serão lotadas na Universidade, no Campus de '
        self.assertIsNone(campus_city([clause+'Sabará.', clause+'Congonhas.']))

    def test_long_opening_is_read_in_page_sized_chunks(self):
        pages = ['página '+('texto ' * 1500)] * 30
        pages.append('2.11. Lotação: as vagas oferecidas neste Edital serão lotadas na Universidade, no Campus de Janaúba.')
        self.assertEqual(campus_city(pages), 'janauba')


class AnnexCityTests(TestCase):
    def test_reads_only_a_complete_numbered_vacancy_table(self):
        table = [
            'ANEXO I – QUADRO GERAL DE VAGAS',
            'Códi  Formação          Local de     Vagas',
            'go                      Atuação',
            '                        Januária/',
            '01    Letras            MG           2',
            '                        Montes',
            '02    Letras            Claros/      1',
            '                        MG',
            'Total                                3',
        ]
        self.assertEqual(annex_cities(['\n'.join(table)], 'MG'), ['januaria', 'montes claros'])
        for rows in (
            table[:-1],
            [line.replace('02    Letras', '03    Letras') for line in table],
            [line.replace('Januária/', 'Endereço') for line in table],
            [line.replace('MG           2', 'SP           2') for line in table],
        ):
            with self.subTest(rows=rows):
                self.assertEqual(annex_cities(['\n'.join(rows)], 'MG'), [])
