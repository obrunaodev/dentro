from datetime import date
from unittest import TestCase

from rebuild.listings.reader_issue_opening import qualify

DAY = date(2026, 11, 23)
SCOPE = 'municipal:executive:31:3106200'
ISSUER = 'Prefeitura Municipal de Belo Horizonte'
FOOTER = 'Município de Belo Horizonte - MG'
DATE = 'Belo Horizonte, 22 de novembro de 2026.'
N = 'CONCURSO PÚBLICO Nº 17/2026'


def section(number, lines):
    return '\n'.join(['DIÁRIO OFICIAL', 'MUNICÍPIO DE BELO HORIZONTE',
                      f'23/11/2026 | Edição nº 321 | Página {number} de 3', *lines])


def fixture():
    return [section(1,[N,'Edital de abertura das inscrições',
                       'A ' + ISSUER + ', Estado de Minas Gerais, por intermédio do Prefeito Municipal,',
                       'torna público que se encontram abertas as inscrições para o Concurso Público destinado ao preenchimento dos cargos.',
                       'O cargo integra o quadro de empregos públicos do Município de Belo Horizonte,',
                       'regido pela Consolidação das Leis do Trabalho – CLT.']),
            section(2,['Modelo do envelope (via SEDEX)', 'À banca', N, ISSUER, 'Cargo: ___________']),
            section(3,[DATE,'Maria da Silva','Prefeita Municipal',FOOTER])]


def read(pages):
    return qualify(SCOPE,pages,0,DAY,'https://gov.example.org/edition.pdf','1'*64)


class RunningHeaderTests(TestCase):
    def test_opening_in_reverse_heading_order_with_contiguous_original_and_signature(self):
        act = read(fixture())
        self.assertEqual(act['identity']['identifier'],'17/2026')
        self.assertEqual(act['identity']['signed_on'],'2026-11-22')

    def test_holds_changed_publisher_employer_form_number_and_competing_acts(self):
        variants = [(0,ISSUER,ISSUER + ' do Sul'), (0,'quadro de empregos','cadastro de empregos'),
                    (1,'Página 2','Página 3'),(1,'Edição nº 321','Edição nº 322'),
                    (1,'Modelo do envelope','Outro edital'),(1,'17/2026','18/2026'),
                    (1,'Cargo:','RETIFICAÇÃO\nCargo:'),(1,'Cargo:','Cargo temporário:'),
                    (2,FOOTER,'Município de Outro - MG'), (2,DATE, 'Outro, 22 de novembro de 2026.')]
        for index, before, after in variants:
            pages = fixture(); pages[index] = pages[index].replace(before,after)
            with self.subTest(before=before), self.assertRaises(ValueError):
                read(pages)
