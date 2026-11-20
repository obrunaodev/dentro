"""Check that backfill accepts only explicit opening-wide assignments."""

from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

from rebuild.catalog.workplace_amendments import (
    amended_names, consolidated_cities, merge_vacancy_rows, preserves_location, replacement_city, revised_campus,
)
from rebuild.catalog.workplace_original import original_cities, summary_cities, vacancy_rows
from rebuild.catalog.workplace_backfill import _evidence, annex_cities, campus_city
from rebuild.institutions.source import digest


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
    def test_prefaced_deadline_and_quota_method_preserve_city_but_a_move_does_not(self):
        notice = ('I – Em razão da inclusão da metodologia de equidade de gênero para o preenchimento '
                  'das vagas reservadas às pessoas negras, fica reaberto o prazo para apresentação de impugnação.\n'
                  'II – No Anexo III – Metodologia de Distribuição das Reservas de Vagas, o quadro '
                  'de cotas é ajustado para se adequar ao Anexo I – Quadro Geral de Vagas.')
        self.assertTrue(preserves_location(notice))
        self.assertFalse(preserves_location(notice+' A lotação muda para outro município.'))

    def test_draw_annulment_can_explicitly_preserve_the_original_locations(self):
        notice = ('Fica anulado o resultado do sorteio público para a distribuição das vagas reservadas. '
                  'A anulação e a realização do novo sorteio não modificam o quantitativo global de 3 vagas, '
                  'nem os códigos, os níveis de ingresso, as cargas horárias e os locais de atuação previstos no Edital.')
        docs = [('2026-11-01','ato de anulacao do sorteio','a',[notice])]
        self.assertEqual(amended_names(['sabara'],docs,'MG'), ['sabara'])
        self.assertEqual(amended_names([],docs,'MG'), [])
    def test_qualification_and_appointment_language_cannot_move_a_workplace(self):
        notice = ('I – No Anexo I – Quadro Geral de Vagas, código 01, na coluna “Formação acadêmica e '
                  'habilitação mínima exigida”, fica alterada a redação, sem alteração do nível, da lotação '
                  'ou do quantitativo de vagas.\n'
                  'II – No item 16, Do Provimento do Cargo: Nomeação, Posse e Exercício, o servidor deverá '
                  'permanecer em exercício na lotação para a qual foi nomeado.')
        self.assertTrue(preserves_location(notice))
        self.assertFalse(preserves_location(notice+' A lotação passa para outro município.'))
    def test_campus_change_uses_the_replacement_clause_and_later_reaffirmation(self):
        clause = ('2.11. Lotação: as vagas oferecidas neste Edital serão lotadas na Universidade, no Campus ')
        change = 'Fica alterada a lotação das vagas. Onde se lê: '+clause+'Sabará. Leia-se: '+clause+'Congonhas.'
        affirm = 'Permanecem inalterados o Anexo I e as demais disposições, inclusive a lotação no Campus Congonhas.'
        docs = [('2026-07-01','1ª retificacao','a',[change]),('2026-07-02','2ª retificacao','b',[affirm])]
        self.assertEqual(amended_names(['sabara'],docs,'MG'),['congonhas'])
        self.assertIsNone(revised_campus('inclusive a lotacao no campus congonhas.'))
    def test_roman_numerals_in_annex_and_subject_are_not_operative_boundaries(self):
        notice = ('V – No Anexo I – Quadro Geral de Vagas, exclusivamente na coluna “Grande Área/Área de '
                  'Conhecimento”, ficam especificadas denominações da área Engenharias I – Estruturas.\n'
                  'Permanecem inalterados, para esses códigos, a carga horária, o local de atuação e o quantitativo.\n'
                  'VI – No Anexo II, ficam atualizados os temas das provas.')
        self.assertTrue(preserves_location(notice))
        self.assertFalse(preserves_location(notice+'\nVII – A lotação passa a ser em outra localidade.'))
    def test_explicit_restoration_recovers_last_verified_version_only(self):
        revised = ('i – fica republicado integralmente o quadro geral de vagas. '
                   'anexo a: local de atuacao: sabara/mg.')
        void = ('i – ficam tornados sem efeito os itens iii e o anexo a da 3ª retificacao, '
                'restabelecendo-se a redacao e as disposicoes anteriormente vigentes.')
        documents = [('2026-11-03','3ª retificacao','a',[revised]),
                     ('2026-11-04','4ª retificacao','b',[void])]
        self.assertEqual(amended_names(['congonhas'],documents,'MG'),['congonhas'])
        self.assertEqual(amended_names([],documents,'MG'),[])
        documents[-1] = ('2026-11-04','4ª retificacao','b',[void.replace('3ª','2ª')])
        self.assertEqual(amended_names(['congonhas'],documents,'MG'),[])

    def test_partial_city_revision_only_changes_authorized_codes(self):
        base = {1:('sabara',2),2:('congonhas',1)}
        annex = '\n'.join([
            'I – Ficam substituídos os códigos 02 do Anexo I.',
            'SUBSTITUIÇÃO PARCIAL DO ANEXO I – QUADRO GERAL DE VAGAS',
            'Código   Formação               Carga         Local de       Vagas',
            '  02     Docente                40 horas      Januária/MG    1    0   0   1',
            'Total                                                        1    0   0   1',
        ])
        docs = [('2026-11-03','1ª retificacao','a',[annex])]
        self.assertEqual(amended_names(['sabara','congonhas'],docs,'MG',original_rows=base),
                         ['januaria','sabara'])
        self.assertEqual(merge_vacancy_rows(base,{2:('januaria',2)},{2}),{})
        self.assertEqual(merge_vacancy_rows(base,{3:('januaria',1)},{3}),{})
        self.assertEqual(merge_vacancy_rows(base,{2:('januaria',1)},{1,2}),{})
    def test_later_rectification_can_void_a_published_replacement_annex(self):
        replacement = ('i – fica republicado integralmente o quadro geral de vagas. '
                       'anexo a: local de atuacao: sabara/mg.')
        void = ('i – ficam tornados sem efeito os itens iii, iv e o anexo a da 3ª retificacao, '
                'restabelecendo-se a redacao anteriormente vigente.')
        audit = []
        docs = [('2026-11-03','retificacao','a',[replacement]),('2026-11-04','retificacao','b',[void])]
        self.assertEqual(amended_names(['congonhas'], docs, 'MG', audit=audit), [])
        self.assertTrue(audit[-1]['voided'])

    def test_void_clears_existing_city_fact_without_replacing_the_opening(self):
        pdf = b'%PDF-1.4\n%%EOF'
        source = {'document_digest':digest(pdf), 'proof_id':'prior'}
        opening = {'identity':{'kind':'edital'}, 'lifecycle':'edital_published',
                   'beneficiary':{'level':'state','jurisdiction_uf':'31'},
                   'facts':{'workplace_cities':['3156700'],'workplace_ufs':['31'],'department_index_url':'official'},
                   'source':source}
        notice = ('i – fica sem efeito o anexo a da 3ª retificacao.')
        docs = [('2026-11-04','retificacao','b',[notice])]
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('MG',)
        with TemporaryDirectory() as directory:
            bodies = Path(directory)
            (bodies / digest(pdf)).write_bytes(pdf)
            with patch('rebuild.catalog.workplace_backfill._pdf_text', return_value=['Opening']), patch(
                    'rebuild.catalog.workplace_backfill.linked_documents', return_value=(docs,'index')):
                observed, reason = _evidence(db, {'acts':[opening]}, bodies, 10, recheck=True)
        self.assertIsNone(reason)
        self.assertIsNone(observed['facts']['workplace_cities'])
        self.assertEqual(observed['identity'], opening['identity'])
        self.assertEqual(observed['source']['document_digest'], digest(pdf))
    def test_qualification_only_clause_preserves_city_but_explicit_move_does_not(self):
        notice = ('i – no anexo i, quadro geral de vagas, ficam alteradas a formação acadêmica e '
                  'habilitação mínima para o código 02.')
        from rebuild.blind.handoff_html import normalized
        self.assertTrue(preserves_location(normalized(notice)))
        self.assertFalse(preserves_location(normalized(notice+' A lotação passa a ser em outro município.')))
    def test_replacement_supersedes_opening_and_deadline_only_notice_keeps_it(self):
        replacement = ('vi – fica substituido integralmente o anexo i – quadro geral de vagas. '
                       'anexo a: local de atuacao: montes claros/mg.')
        notice = ('i – fica reaberto, em carater excepcional, o prazo para apresentacao de impugnacao '
                  'em razao das alteracoes substanciais no quadro geral de vagas.')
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
    def test_totalless_vacancy_table_requires_same_edital_grand_total(self):
        header = 'Código      Formação                Carga       Local de       Tot'
        left, right = header.index('Local'), header.index('Tot')
        row = ' 001 Docente'.ljust(header.index('Carga'))+'40'
        annex = ['ANEXO I – QUADRO GERAL DE VAGAS', header, ' '*left+'Sabará/',
                 row.ljust(right+1)+'2     0     sorteado', ' '*left+'MG', 'Observações:']
        self.assertEqual(vacancy_rows(['\n'.join(annex)],'MG'), {})
        total = 'Este Edital oferta o total de 2 (duas) vagas.'
        self.assertEqual(vacancy_rows(['\n'.join(annex),total],'MG'), {1:('sabara',2)})
        self.assertEqual(vacancy_rows(['\n'.join(annex),total.replace('2 (duas)','3 (três)')],'MG'), {})
    def test_split_location_heading_and_total_preserve_wrapped_city_rows(self):
        header = 'Nível                             Carg    Local       Vagas'
        city = header.index('Local')
        lines = ['ANEXO I – QUADRO GERAL DE VAGAS',
                 'Vinculadas às áreas de atuação, conforme o local de atuação.',
                 header, 'Códi      Formação'.ljust(city)+'de',
                 ' '*city+'Sabará/',
                 '',
                 '01  Docente'.ljust(city+12)+'2  0  1  1',
                 '',
                 ' '*city+'MG',
                 'Tota',
                 ' -         -'.ljust(city+12)+'2  0  1  1',
                 'l']
        self.assertEqual(vacancy_rows(['\n'.join(lines)],'MG'), {1:('sabara',2)})
        lines[6] = lines[6].replace('2  0  1  1','2  0  0  1')
        self.assertEqual(vacancy_rows(['\n'.join(lines)],'MG'), {})
    def test_numeric_hours_use_the_printed_location_and_total_columns(self):
        header = 'Código      Formação                Carga       Local de       Total de'
        left, right = header.index('Local'), header.index('Total')
        row = ' 02         Docente'.ljust(header.index('Carga'))+'40'
        content = ['ANEXO I – QUADRO GERAL DE VAGAS',header,
                   ' '*left+'Januária/',
                   row.ljust(right+1)+'2      0      0      2',
                   ' '*left+'MG',
                   'Total  2  0  0  2']
        self.assertEqual(vacancy_rows(['\n'.join(content)], 'MG', partial=True), {})
        content[0] = 'SUBSTITUIÇÃO PARCIAL DO ANEXO I – QUADRO GERAL DE VAGAS'
        self.assertEqual(vacancy_rows(['\n'.join(content)], 'MG', partial=True), {2:('januaria',2)})
    def test_compact_summary_must_agree_with_original_annex_and_cover_every_code(self):
        original = 'ANEXO I – QUADRO GERAL DE VAGAS\n01  Docente\n02  Docente\nTotal  3  0  0  3\nANEXO II – PROVAS'
        summary = 'Código Nível Local Vagas\n1 Mestre Sabará 2\n2 Doutor Congonhas/MG 1\nTotal 3'
        self.assertEqual(summary_cities([original,summary], 'MG'), ['congonhas','sabara'])
        self.assertEqual(summary_cities([original.replace('  3','  4'),summary], 'MG'), [])
        self.assertEqual(summary_cities([original,summary.replace('2 Doutor','3 Doutor')], 'MG'), [])
        self.assertEqual(summary_cities([original,summary.replace('Congonhas/MG','Congonhas/RJ')], 'MG'), [])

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
        republished = revised[0].replace('SUBSTITUIÇÃO INTEGRAL', 'REPUBLICAÇÃO INTEGRAL')
        republished = republished.replace('SUBSTITUÍDO integralmente o quadro', 'REPUBLICADO integralmente o quadro')
        self.assertEqual(amended_names([], [('2026-11-01',label,'b',[republished,pages[1]])], 'MG'),
                         ['montes claros','sabara'])
