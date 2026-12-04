"""Check exact retention and physical scope for a multi-page official DOU act."""
from copy import deepcopy
from datetime import date
from html import escape
from io import BytesIO
import shutil
from textwrap import wrap
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rebuild.institutions.source import digest
from rebuild.listings.daily_dou_article import read_article
from rebuild.listings.daily_dou_continuation import MAX_PAGES, capture, literal_proof, replay
from rebuild.listings.daily_dou_literal import _locations
from rebuild.listings.daily_dou_page_scope import MAX_TOKENS, PrintedScope, check_join, tokens


DAY = date(2024, 10, 11)
TITLE = 'EDITAL Nº 11/2024'
ROLE = 'Analista de Tecnologia da Informação - Ciência de Dados'
START = (TITLE + ' A autoridade federal torna pública a abertura das inscrições para o concurso público '
         'do quadro permanente de pessoal com a data comprovada de realização.')
CLOSE = ('Em Brasília, de acordo com a legislação federal aplicável, assino este edital '
         'com as disposições finais da administração pública federal.')
FIRST_TEXT = ('A publicação descreve a lotação, os requisitos, as jornadas e atribuições de cada cargo. '
              'A inscrição ocorrerá diretamente no serviço federal.')
NEXT_TEXT = ROLE + ' para o quadro técnico do órgão com uma vaga imediata. ' + CLOSE
PUBLICATION = {'url': 'https://www.in.gov.br/web/dou/-/edital-n-11/2024-12345',
               'title': TITLE, 'date': DAY.isoformat(), 'publication_id': '12345', 'section': 'DO3',
               'listing_url': 'https://www.in.gov.br/leiturajornal?data=11-10-2024&secao=do3',
               'issuer': 'Ministério da Educação/Instituto Federal',
               'locator': {'edition_number': '198', 'page': '38'}}


def article(body=START + ' ' + FIRST_TEXT + ' ' + NEXT_TEXT):
    issuer = PUBLICATION['issuer']
    certified = 'http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=11/10/2024&jornal=530&pagina=38'
    return (f'<a id="versao-certificada" href="{escape(certified)}">PDF</a>'
            '<article id="materia"><div class="detalhes-dou"><p>Publicado em: 11/10/2024 | Edição: 198 |'
            f' Seção: 3 | Página: 38</p><p>Órgão: {issuer}</p></div>'
            f'<div class="texto-dou"><html><body><p>{body}</p></body></html></div>'
            '<div class="informacao-conteudo-dou">Este conteúdo não substitui o publicado na '
            'versão certificada.</div></article>').encode()


def receipt(url, raw, medium):
    return {'raw': raw, 'sha256': digest(raw), 'requested_url': url, 'url': url,
            'hops': [{'url': url, 'status': 200}], 'content_type': medium,
            'retrieved_at': '2026-11-18T12:00:00+00:00'}


def pdf(page_number, lines):
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject(key): NameObject(value) for key, value in (
        ('/Type', '/Font'), ('/Subtype', '/Type1'), ('/BaseFont', '/Helvetica'), ('/Encoding', '/WinAnsiEncoding'))})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    printed = ['Seção 3      ISSN 1677-7069     Nº 198, sexta-feira, 11 de outubro de 2024', *lines,
               f'http://www.in.gov.br/autenticidade.html, pelo código 053020241011{page_number:05}']
    literals = [line.replace(chr(92), chr(92) * 2).replace('(', r'\(').replace(')', r'\)')
                for line in printed]
    stream = DecodedStreamObject()
    stream.set_data(('BT /F1 9 Tf 36 746 Td 12 TL ' + ' T* '.join(
        f'({line}) Tj' for line in literals) + ' ET').encode('cp1252'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class ArticleTests(unittest.TestCase):
    def test_matches_closed_article_and_excludes_surrounding_content(self):
        raw = article() + b'<div>Unrelated designation</div>'
        text = read_article(PUBLICATION, DAY, receipt(PUBLICATION['url'], raw, 'text/html'))
        self.assertIn(ROLE, text)
        self.assertNotIn('Unrelated designation', text)

    def test_rejects_unclosed_duplicate_or_wrong_official_article(self):
        original = article()
        for raw, error in (
            (original.replace(b'</article>', b''), 'explicitly closed'),
            (original.replace(b'pagina=38', b'pagina=39'), 'printed starting page'),
            (original.replace(b'198', b'199'), 'exact listing'),
            (original + original, 'explicitly closed'),
            (original.replace(b'11/2024', b'12/2024'), 'exact listing'),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                read_article(PUBLICATION, DAY, receipt(PUBLICATION['url'], raw, 'text/html'))

    def test_reconstructs_wrapped_table_role_without_other_column_words(self):
        rows = [('Ciência', 18, 10), ('de', 32, 10), ('Dados', 40, 10), ('outra', 52, 10),
                ('Aplicados', 20, 19), ('palavra', 52, 19)]
        words = [{'text': value, 'bbox': [x, y, x + len(value), y + 9]} for value, x, y in rows]
        self.assertEqual(_locations(words, tokens('Ciência de Dados Aplicados')), [])
        words.insert(0, {'text': 'Estudos', 'bbox': [1, 10, 8, 19]})
        self.assertEqual(_locations(words, tokens('Estudos Ciência de Dados Aplicados')), [(0, 1, 2, 3, 5)])

    def test_shared_caption_needs_the_exact_article_context(self):
        text = START + ' ' + NEXT_TEXT
        outside = ROLE + ' ' + 'fundo ' * 40
        native = (outside + text).split()
        words = [{'text': word, 'bbox': [index * 10, 10, index * 10 + 6, 19]}
                 for index, word in enumerate(native)]
        record = {'page': 1, 'printed_page': 38, 'sha256': 'a' * 64,
                  'scope': {'start': 0, 'stop': len(words), 'article_start': 0, 'article_stop': len(tokens(text))}}
        candidate = {'article_text': text, 'manifest': {'pages': [record]}, 'native_words': [words]}
        proof = literal_proof(candidate, ROLE)
        self.assertEqual(proof['start'], len((outside + START).split()))


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class PrintedContinuationTests(unittest.TestCase):
    def setUp(self):
        self.article = article()
        self.pdfs = {
            '38': pdf(38, ['Outra matéria de autoridade anterior com texto sem relação.', TITLE,
                           *wrap(START.removeprefix(TITLE + ' ') + ' ' + FIRST_TEXT, width=95)]),
            '39': pdf(39, [ROLE, *wrap(NEXT_TEXT.removeprefix(ROLE + ' '), width=92),
                           'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.']),
        }
        self.fetched = []

    def fetch(self, url, allowed, deadline, *, max_bytes):
        self.assertEqual(allowed, [url])
        if url == PUBLICATION['url']:
            return receipt(url, self.article, 'text/html')
        page, = parse_qs(urlsplit(url).query)['pagina']
        self.fetched.append(page)
        return receipt(url, self.pdfs[page], 'application/pdf')

    def test_retains_two_ordered_pages_and_replays_exact_role_once(self):
        candidate, bodies = capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)
        self.assertEqual(self.fetched, ['38', '39'])
        manifest = candidate['manifest']
        self.assertEqual(manifest['page_count'], 2)
        self.assertTrue(manifest['pages'][-1]['scope']['closure'])
        self.assertEqual(manifest['pages'][1]['sha256'], digest(self.pdfs['39']))
        self.assertEqual(replay(manifest, bodies), candidate)
        proof = literal_proof(candidate, ROLE)
        self.assertEqual((proof['page'], proof['printed_page']), (2, 39))
        self.assertGreater(proof['stop'], proof['start'])
        for literal in ('autoridade anterior', 'Gestor de Tecnologia Distrital'):
            with self.subTest(literal=literal), self.assertRaisesRegex(ValueError, 'article-owned'):
                literal_proof(candidate, literal)

    def test_rejects_a_pdf_for_the_wrong_printed_page(self):
        self.pdfs['39'] = self.pdfs['38']
        with self.assertRaisesRegex(ValueError, 'exact issue'):
            capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)

    def test_longer_opening_anchor_distinguishes_self_citations_and_adjacent_edital(self):
        shared = TITLE + ' A autoridade federal torna'
        citation = shared + ' expressa uma referência posterior ao original em seu capítulo de prazos.'
        adjacent = shared + ' definitivo o saldo de outro procedimento de seleção.'
        continued = FIRST_TEXT + ' ' + citation
        self.article = article(START + ' ' + continued + ' ' + NEXT_TEXT)
        self.pdfs['38'] = pdf(38, [adjacent, *wrap(START + ' ' + continued, width=92)])
        candidate, bodies = capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)
        with self.assertRaisesRegex(ValueError, 'article-owned'):
            literal_proof(candidate, 'saldo de outro procedimento')

        for opening_lines in ([adjacent], wrap(START, width=90) * 2):
            self.pdfs['38'] = pdf(38, [*opening_lines, *wrap(continued, width=92)])
            with self.subTest(opening_lines=opening_lines), self.assertRaisesRegex(ValueError, 'exact article'):
                capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)

    def test_a_short_heading_opens_the_act_across_an_interleaved_signature(self):
        body = wrap(START.removeprefix(TITLE + ' ') + ' ' + FIRST_TEXT, width=95)
        self.pdfs['38'] = pdf(38, ['Outra matéria de autoridade anterior com texto sem relação.', TITLE,
                                   'MARIA DA SILVA Reitora', *body])
        candidate, bodies = capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)
        self.assertEqual(candidate['manifest']['page_count'], 2)
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)

        repeated = [TITLE + ' revogado.', TITLE, 'MARIA DA SILVA Reitora', *body]
        far = [TITLE, 'MARIA DA SILVA Reitora da autoridade anterior que assina com cargo e lotação '
                      'descritos por extenso', *body]
        for lines in (repeated, far):
            self.pdfs['38'] = pdf(38, lines)
            with self.subTest(lines=lines[:2]), self.assertRaisesRegex(ValueError, 'exact article'):
                capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)

    def long_act(self, pages):
        parts = [f'O capítulo {n} trata da etapa {n} com prazo de {n} dias úteis para recurso da fase {n}.'
                 for n in range(pages)]
        self.article = article(START + ' ' + ' '.join(parts) + ' ' + CLOSE)
        self.pdfs = {str(38 + n): pdf(38 + n, wrap(part, width=92)) for n, part in enumerate(parts)}
        self.pdfs['38'] = pdf(38, wrap(START + ' ' + parts[0], width=92))
        self.pdfs[str(37 + pages)] = pdf(37 + pages, wrap(parts[-1] + ' ' + CLOSE, width=92))

    def test_a_long_act_is_followed_up_to_its_page_limit(self):
        # 406/2026 of 2026-11-12 is proven on 23 printed pages.
        self.long_act(23)
        candidate, bodies = capture(PUBLICATION, DAY, time.monotonic() + 60, self.fetch)
        self.assertEqual((candidate['manifest']['page_count'], self.fetched[-1]), (23, '60'))
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)

        self.long_act(MAX_PAGES + 1)
        self.fetched = []
        with self.assertRaisesRegex(ValueError, 'continuation limit'):
            capture(PUBLICATION, DAY, time.monotonic() + 60, self.fetch)
        self.assertEqual(len(self.fetched), MAX_PAGES)

    def test_an_act_is_read_up_to_its_word_limit(self):
        # Edital Específico 13/CNU of 2026-11-26 has 146,041 words; its pages are then read, not the act refused.
        for words, refused in ((146_041, False), (MAX_TOKENS + 1, True)):
            filler = ' '.join(['ab'] * (words - len(tokens(START + ' ' + CLOSE))))
            self.article = article(START + ' ' + filler + ' ' + CLOSE)
            self.fetched = []
            with self.subTest(words=words), self.assertRaises(ValueError) as caught:
                capture(PUBLICATION, DAY, time.monotonic() + 60, self.fetch)
            self.assertEqual('word boundary' in str(caught.exception), refused)
            self.assertEqual(bool(self.fetched), not refused)

    def test_replay_refuses_changed_pdf_or_derived_word_scope(self):
        candidate, bodies = capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)
        manifest = candidate['manifest']
        changed = deepcopy(manifest)
        changed['pages'][1]['scope']['stop'] += 1
        with self.assertRaisesRegex(ValueError, 'differs'):
            replay(changed, bodies)
        checksum = manifest['pages'][1]['sha256']
        with self.assertRaisesRegex(ValueError, 'body missing'):
            replay(manifest, {key: raw for key, raw in bodies.items() if key != checksum})
        with self.assertRaisesRegex(ValueError, 'direct DOU PDF'):
            replay(manifest, bodies | {checksum: bodies[checksum] + b'changed'})


class JoinTests(unittest.TestCase):
    def test_a_page_foot_word_may_overlap_the_next_page_by_two_words(self):
        article = tuple(str(index) for index in range(200))
        left = PrintedScope(0, 100, 0, 100, 0, 100, False)
        for start in (98, 99, 100):
            check_join(article, left, article[:100], PrintedScope(start, 200, 0, 100, 0, 100, True), article[start:])
        with self.assertRaisesRegex(ValueError, 'overlap'):
            check_join(article, left, article[:100], PrintedScope(97, 200, 0, 103, 0, 103, True), article[97:])


if __name__ == '__main__':
    unittest.main()
