"""Check that backfill accepts only explicit opening-wide assignments."""

from unittest import TestCase

from rebuild.catalog.workplace_amendments import amended_names, consolidated_cities, replacement_city
from rebuild.catalog.workplace_original import original_cities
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


class AmendmentCityTests(TestCase):
    def test_replacement_supersedes_opening_and_deadline_only_notice_keeps_it(self):
        replacement = ('vi – fica substituido integralmente o anexo i – quadro geral de vagas. '
                       'anexo a: local de atuacao: montes claros/mg.')
        notice = ('i – fica reaberto, em carater excepcional, o prazo para apresentacao de impugnacao '
                  'em razao das mudancas no quadro geral de vagas.')
        documents = [('2026-10-02', 'retificacao', 'a', [replacement]),
                     ('2026-10-03', 'retificacao', 'b', [notice])]
        self.assertEqual(amended_names(['sabara'], documents, 'MG'), ['montes claros'])
        self.assertEqual(amended_names(['sabara'], documents + [
            ('2026-10-04', 'ato de anulacao', 'c', ['i – fica anulado o sorteio de vagas.'])], 'MG'), [])

    def test_workplace_change_without_complete_replacement_clears_prior_result(self):
        partial = 'i – fica alterada a lotacao do codigo 07. local de atuacao: sabara/mg.'
        self.assertIsNone(replacement_city(partial, 'MG'))
        self.assertEqual(amended_names(['montes claros'], [('2026-11-02','retificacao','a',[partial])], 'MG'), [])
        duplicate = ('i – fica substituido integralmente o anexo i. local de atuacao: sabara/mg. '
                     'local de atuacao: montes claros/mg.')
        self.assertIsNone(replacement_city(duplicate, 'MG'))

    def test_consolidated_table_requires_every_city_and_verified_totals(self):
        table = ('QUADRO GERAL DE VAGAS CONSOLIDADO APÓS O SORTEIO PÚBLICO\n'
                 '  01       Educação              40 horas        Almenara/MG       2  0  1  1\n'
                 '  02       Educação              40 horas        Januária/MG       3  1  0  2\n'
                 'Total        -                       -                -            5  1  1  3')
        self.assertEqual(consolidated_cities([table], 'MG'), ['almenara','januaria'])
        for broken in (table.replace('Januária/MG',''), table.replace('5  1  1  3','6  1  1  4'),
                       table.replace('02       Educação','03       Educação')):
            self.assertEqual(consolidated_cities([broken], 'MG'), [])
        label = 'ato complementar – quadro geral de vagas consolidado'
        explicit = 'iii – permanecem integralmente inalterados o anexo i – quadro geral de vagas.'
        docs = [('2026-09-02',label,'a',[table]),('2026-10-03','retificacao','b',[explicit])]
        self.assertEqual(amended_names([], docs, 'MG'), ['almenara','januaria'])
        docs[-1] = ('2026-10-03','retificacao','c',[explicit+' iv – a lotação do código 02 passa a ser outro município.'])
        self.assertEqual(amended_names([], docs, 'MG'), [])

    def test_consolidated_location_column_can_wrap_around_the_numbered_row(self):
        header = 'Código   Formação                  Carga       Local de       Total de'
        location = header.index('Local')
        table = [
            'QUADRO GERAL DE VAGAS CONSOLIDADO APÓS O SORTEIO PÚBLICO',
            header, ' '*location+'Atuação',
            ' '*(location-2)+'Montes',
            '  01     Letras'.ljust(location+2)+'Claros/MG'.ljust(17)+'2  0  1  1',
            'Total  -  -  2  0  1  1',
        ]
        self.assertEqual(consolidated_cities(['\n'.join(table)], 'MG'), ['montes claros'])
        table[3] = ' '*(location-2)+'Sabará/MG'
        self.assertEqual(consolidated_cities(['\n'.join(table)], 'MG'), [])

    def test_draw_annulment_explicitly_preserves_verified_original_workplaces(self):
        text = ('Art. 1º ANULAR o resultado consolidado do sorteio público. '
                'Permanecem preservados os códigos de vagas, as cargas horárias e os locais de atuação.')
        label = 'ato de anulacao do sorteio'
        self.assertEqual(amended_names(['sabara'], [('2026-11-02',label,'a',[text])], 'MG'), ['sabara'])
        self.assertEqual(amended_names([], [('2026-11-02',label,'a',[text])], 'MG'), [])
        changed = ['i – fica alterada a lotação para outra cidade.']
        docs = [('2026-10-03','retificacao','b',changed),('2026-11-02',label,'a',[text])]
        self.assertEqual(amended_names(['sabara'], docs, 'MG'), [])
        self.assertEqual(amended_names(['sabara'], [('2026-11-02',label,'a',[text.split('.')[0]])], 'MG'), [])


class OriginalCityTests(TestCase):
    def test_reassembles_city_and_uf_across_rows_and_pages(self):
        pages = ['\n'.join([
            'ANEXO I – QUADRO GERAL DE VAGAS',
            'Código   Formação               Carga         Local de       Vagas',
            '                                              Sabará/M',
            ' 001     Docente                40 horas                        2    0   0   2',
            '                                                  G',
        ]), '\n'.join([
            '                                             Montes',
            ' 002     Docente               40 horas                        1    0   0   1',
            '                                             Claros/MG',
            'Total                                                          3    0   0   3',
        ])]
        self.assertEqual(original_cities(pages, 'MG'), ['montes claros','sabara'])
        self.assertEqual(original_cities([pages[0].replace('Sabará/M','Sabará/S'),pages[1]], 'MG'), [])
        self.assertEqual(original_cities([pages[0],pages[1].replace('003','004').replace('002','003')], 'MG'), [])
        self.assertEqual(original_cities([pages[0],pages[1].replace('3    0   0   3','4    0   0   4')], 'MG'), [])
        revised = [pages[0].replace('ANEXO I', 'SUBSTITUIÇÃO INTEGRAL DO ANEXO I'),pages[1]]
        label = 'retificacao'
        self.assertEqual(amended_names([], [('2026-11-01',label,'a',revised)], 'MG'), [])
        revised[0] = 'I – FICA SUBSTITUÍDO integralmente o quadro de vagas.\n'+revised[0]
        self.assertEqual(amended_names([], [('2026-11-01',label,'a',revised)], 'MG'), ['montes claros','sabara'])
