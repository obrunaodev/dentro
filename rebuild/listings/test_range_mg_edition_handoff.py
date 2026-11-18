"""Check conservative SEPLAG opening parentage and publication date discovery."""
from datetime import date
import unittest

from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_mg_edition_handoff import _opening_row, _opening_words, publication_hint


THROUGH = date(2026, 10, 12)


class GalleryPublicationTests(unittest.TestCase):
    def test_publication_row_accepts_abbreviated_year_only_for_matching_notice(self):
        self.assertEqual(publication_hint(['Publicação do Edital    04/03/26'], 2026, THROUGH),
                         date(2026, 3, 4))
        for value in ('Publicação do Edital 04/03/25', 'Publicação do Edital de retificação 04/03/26',
                      'Resultado da publicação do Edital 04/03/26'):
            with self.assertRaises(SourceFailure):
                publication_hint([value], 2026, THROUGH)

    def test_explicit_opening_beats_consolidated_copy_and_ambiguous_rows_fail(self):
        notice = 'Edital SGP/AG Nº 08/2026'
        rows = [{'title': 'Edital de abertura SGP/AG Nº8/2026', 'pdf_urls': ['one']},
                {'title': notice + ' (Consolidado - atos de retificação I e II)', 'pdf_urls': ['two']},
                {'title': 'Edital OUTRA Nº8/2026', 'pdf_urls': ['foreign']}]
        def select(rows):
            return _opening_row({'titles': [notice], 'pages': [{'rows': len(rows)}], 'attachments': rows})[0]
        self.assertEqual(select(rows), rows[0])
        self.assertEqual(select(rows[1:]), rows[1])
        with self.assertRaises(SourceFailure):
            select([rows[1], rows[1]])
        with self.assertRaises(SourceFailure):
            select(rows[2:])

    def test_rewritten_opening_still_requires_same_enumerated_jobs(self):
        roles = ('Concurso Público para provimento dos cargos de Analista de Planejamento e Gestão Regional, '
                 'Pesquisador em Economia e Políticas Públicas e Técnico em Atividades de Desenvolvimento')
        original = 'Tornam público, que estão abertas as inscrições do ' + roles + ' na Fundação Metropolitana.'
        updated = 'Tornam pública a abertura das inscrições do ' + roles + ', do quadro de pessoal da Fundação.'
        self.assertEqual(_opening_words(original), _opening_words(updated))
        self.assertNotEqual(_opening_words(original), _opening_words(updated.replace('Economia', 'Engenharia')))

    def test_publication_day_is_read_only_from_the_edital_publication_row(self):
        lines = ['Assinatura: 16/07/2026',
                 'Publicação/Divulgação do Edital do Concurso Público Regional',
                 'Até 18/07/2026',
                 'Período de Inscrição no Concurso Público 20/07/2026 a 24/07/2026']
        stamp = publication_hint(['\n'.join(lines)], 2026, THROUGH)
        self.assertEqual(stamp, date(2026, 7, 18))
        for page in ('\n'.join(lines[:1] + lines[3:]),
                     '\n'.join(lines[:2] + lines[3:]),
                     '\n'.join(lines + ['Publicação do Edital de Concurso Público 17/07/2026']),
                     '\n'.join(lines).replace('Até 18/07/2026', 'Até 22/12/2026')):
            with self.subTest(page=page), self.assertRaisesRegex(SourceFailure, 'mg_edition_publication_hint'):
                publication_hint([page], 2026, THROUGH)

    def test_only_an_exact_original_under_the_verified_gallery_counts(self):
        title = 'Edital SEPLAG/IEP Nº 03/2026'
        first = {'title': title + ' - Retificação', 'pdf_urls': ['https://www.mg.gov.br/retificacao.pdf']}
        second = {'title': title, 'pdf_urls': ['https://www.mg.gov.br/abertura.pdf']}
        pages = [{'rows': 1, 'url': 'https://www.mg.gov.br/gallery?page=0'},
                 {'rows': 1, 'url': 'https://www.mg.gov.br/gallery?page=1'}]
        gallery = {'titles': [title], 'pages': pages, 'attachments': [first, second]}
        self.assertEqual(_opening_row(gallery), (second, pages[1]))
        gallery['attachments'][0] = dict(second, pdf_urls=second['pdf_urls'] * 2)
        with self.assertRaisesRegex(SourceFailure, 'mg_edition_original_gallery_row'):
            _opening_row(gallery)

    def test_declaration_fingerprint_covers_distinctive_scope_across_renditions(self):
        clause = ('torna pública a realização do Concurso Público para provimento efetivo de cargos '
                  'da carreira de Especialista em Registros Públicos do quadro de pessoal da '
                  'Secretaria de Gestão, voltado ao atendimento dos serviços estaduais e à revisão '
                  'de seus registros, observadas as regras aqui definidas.')
        self.assertEqual(_opening_words(clause), _opening_words(clause.upper().replace('para ', 'para\n')))
        self.assertNotEqual(_opening_words(clause), _opening_words(clause.replace('Registros', 'Dados')))
        with self.assertRaisesRegex(SourceFailure, 'mg_edition_opening_declaration'):
            _opening_words(clause.replace('torna pública a realização', 'divulga o resultado'))
