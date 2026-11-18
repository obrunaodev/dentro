"""Require closed faculty scope to classify real subject areas."""
from unittest import TestCase

from rebuild.listings.faculty_specialties import closed_specialties


CORRECTION = ('permanecem integralmente inalterados o anexo i – quadro geral de vagas, '
              'consolidado pelo ato complementar nº 6/2025, apos o sorteio, com 2 (duas) '
              'vagas distribuidas entre os codigos 001 a 002')


def table(areas, *, footer='Total      2      0      0      2'):
    rows = [
        f'         {area}\n {index:03d}{" " * 43}IV - Mestre       40 horas     1  0  0  1\n'
        for index, area in enumerate(areas, 1)
    ]
    return ['EDITAL Nº 7/2025\nATO COMPLEMENTAR Nº 06/2025\nANEXO I\n'
            'QUADRO GERAL DE VAGAS CONSOLIDADO APÓS O SORTEIO PÚBLICO\n'
            'Código       Grande Área/Área de Conhecimento    Nível de ingresso\n'
            + '\n'.join(rows) + footer]


class FacultyClassificationTests(TestCase):
    def test_closed_non_it_table_and_explicit_it_specialty(self):
        cases = ((['CIÊNCIAS DA SAÚDE/EDUCAÇÃO FÍSICA', 'CIÊNCIAS BIOLÓGICAS/GENÉTICA'], 'ineligible'),
                 (['CIÊNCIAS DA SAÚDE/EDUCAÇÃO FÍSICA', 'CIÊNCIA DA COMPUTAÇÃO'], 'eligible'),
                 (['CIÊNCIAS DA SAÚDE/EDUCAÇÃO FÍSICA', 'INTERDISCIPLINAR/CIÊNCIAS'], 'unresolved'))
        for areas, expected in cases:
            with self.subTest(expected=expected):
                status, rows = closed_specialties(table(areas), CORRECTION, '7', '2025')
                self.assertEqual(status, expected)
                self.assertEqual(len(rows), 0 if expected == 'unresolved' else 2)

    def test_truncated_or_inconsistent_table_and_wrong_correction_stay_unresolved(self):
        area = 'CIÊNCIA DA COMPUTAÇÃO'
        for pages, correction in ((table([area]), CORRECTION),
                                  (table([area, area], footer='Total 3 0 0 3'), CORRECTION),
                                  (table([area, area]), CORRECTION.replace('6/2025', '8/2025')),
                                  (table([area, area]), CORRECTION.replace('inalterados', 'alterados'))):
            self.assertEqual(closed_specialties(pages, correction, '7', '2025'), ('unresolved', []))
