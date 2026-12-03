"""The printed-continuation proof with its text read from INLABS (manifest version 2)."""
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

from rebuild.core.encoding import digest
from rebuild.listings.daily_dou_continuation import capture, capture_inlabs, replay
from rebuild.listings.daily_dou_page_scope import tokens
from rebuild.listings.inlabs_listing import viewer_url
from rebuild.listings.test_range_inlabs import article as xml_article, section_zip

DAY = date(2024, 10, 11)
TITLE = 'EDITAL Nº 11/2024'
START = (TITLE + ' A autoridade federal torna pública a abertura das inscrições para o concurso público '
         'do quadro permanente de pessoal com a data comprovada de realização.')
FIRST_TEXT = ('A publicação descreve a lotação, os requisitos, as jornadas e atribuições de cada cargo. '
              'A inscrição ocorrerá diretamente no serviço federal.')
ROLE = 'Analista de Tecnologia da Informação - Ciência de Dados'
CLOSE = ('Em Brasília, de acordo com a legislação federal aplicável, assino este edital '
         'com as disposições finais da administração pública federal.')
NEXT_TEXT = ROLE + ' para o quadro técnico do órgão com uma vaga imediata. ' + CLOSE
PUBLICATION = {'url': 'https://www.in.gov.br/web/dou/-/edital-n-11/2024-12345',
               'title': TITLE, 'date': DAY.isoformat(), 'publication_id': '12345', 'section': 'DO3',
               'listing_url': 'https://www.in.gov.br/leiturajornal?data=11-10-2024&secao=do3',
               'issuer': 'Ministério da Educação/Instituto Federal',
               'locator': {'edition_number': '198', 'page': '38'}}


def pdf(page_number, lines):
    """One printed DOU page whose masthead and authenticity code pass Dentro's page check."""
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject(key): NameObject(value) for key, value in (
        ('/Type', '/Font'), ('/Subtype', '/Type1'), ('/BaseFont', '/Helvetica'), ('/Encoding', '/WinAnsiEncoding'))})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    printed = ['Seção 3      ISSN 1677-7069     Nº 198, sexta-feira, 11 de outubro de 2024', *lines,
               f'http://www.in.gov.br/autenticidade.html, pelo código 053020241011{page_number:05}']
    literals = [line.replace(chr(92), chr(92) * 2).replace('(', r'\(').replace(')', r'\)') for line in printed]
    stream = DecodedStreamObject()
    stream.set_data(('BT /F1 9 Tf 36 746 Td 12 TL ' + ' T* '.join(
        f'({line}) Tj' for line in literals) + ' ET').encode('cp1252'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def article_page():
    certified = 'http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=11/10/2024&jornal=530&pagina=38'
    return (f'<a id="versao-certificada" href="{escape(certified)}">PDF</a>'
            '<article id="materia"><div class="detalhes-dou"><p>Publicado em: 11/10/2024 | Edição: 198 |'
            f' Seção: 3 | Página: 38</p><p>Órgão: {PUBLICATION["issuer"]}</p></div>'
            f'<div class="texto-dou"><p>{START} {FIRST_TEXT} {NEXT_TEXT}</p></div>'
            '<div class="informacao-conteudo-dou">Este conteúdo não substitui o publicado na '
            'versão certificada.</div></article>').encode()


def inlabs_zip(extra=None, **changes):
    """The same act as INLABS publishes it: two XML parts with one idMateria, pages 38 and 39."""
    common = {'edition': '198', 'pub_date': '11/10/2024'} | changes
    return section_zip({**(extra or {}),
        '530_20241011_2.xml': xml_article('777', 39, '', f'<p>{NEXT_TEXT}</p>', **common),
        '530_20241011_1.xml': xml_article('777', 38, TITLE, f'<p class="identifica">{TITLE}</p>'
                                          f'<p>{START.removeprefix(TITLE + " ")} {FIRST_TEXT}</p>', **common),
        '530_20241011_9.xml': xml_article('778', 39, 'EDITAL Nº 12/2024', '<p>Outro edital.</p>', **common),
    })


SIGNATURE = 'MARIA DA SILVA PEREIRA Reitora'


def single_page_zip(signature=SIGNATURE):
    """A one-page act whose INLABS text ends with its signatory, as INLABS publishes the signature block."""
    body = f'<p class="identifica">{TITLE}</p><p>{START.removeprefix(TITLE + " ")} {FIRST_TEXT}</p><p>{signature}</p>'
    return section_zip({'530_20241011_1.xml': xml_article('777', 38, TITLE, body, edition='198',
                                                          pub_date='11/10/2024')})


def receipt(url, raw, medium):
    return {'raw': raw, 'sha256': digest(raw), 'requested_url': url, 'url': url,
            'hops': [{'url': url, 'status': 200}], 'content_type': medium,
            'retrieved_at': '2026-11-30T12:00:00+00:00'}


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class InlabsContinuation(unittest.TestCase):
    def setUp(self):
        self.pdfs = {
            '38': pdf(38, ['Outra matéria de autoridade anterior com texto sem relação.', TITLE,
                           *wrap(START.removeprefix(TITLE + ' ') + ' ' + FIRST_TEXT, width=95)]),
            '39': pdf(39, [ROLE, *wrap(NEXT_TEXT.removeprefix(ROLE + ' '), width=92),
                           'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.']),
        }
        self.fetched = []
        raw = inlabs_zip()
        self.source = {'raw': raw, 'sha256': digest(raw), 'section': 'DO3', 'id_materia': '777',
                       'url': 'https://inlabs.in.gov.br/index.php?p=2024-10-11&dl=2024-10-11-DO3.zip',
                       'retrieved_at': '2026-11-30T13:00:00+00:00'}

    def fetch(self, url, allowed, deadline, *, max_bytes):
        if url == PUBLICATION['url']:
            return receipt(url, article_page(), 'text/html')
        page, = parse_qs(urlsplit(url).query)['pagina']
        self.fetched.append(page)
        return receipt(url, self.pdfs[page], 'application/pdf')

    def capture(self, section_anchors=True, **changes):
        return capture_inlabs(PUBLICATION, DAY, time.monotonic() + 30, self.fetch, self.source | changes,
                              section_anchors=section_anchors)

    def test_inlabs_text_gives_the_same_printed_proof_as_the_article_page(self):
        from_inlabs, bodies = self.capture()
        from_article, _ = capture(PUBLICATION, DAY, time.monotonic() + 30, self.fetch)
        manifest = from_inlabs['manifest']
        self.assertEqual((manifest['version'], from_article['manifest']['version']), (2, 1))
        self.assertNotIn('article', manifest)
        self.assertEqual(manifest['inlabs']['id_materia'], '777')
        self.assertEqual([part['page'] for part in manifest['inlabs']['parts']], [38, 39])
        self.assertEqual(manifest['pages'], from_article['manifest']['pages'])
        self.assertEqual(from_inlabs['article_text'], from_article['article_text'])
        self.assertEqual(set(bodies), {self.source['sha256'], *(page['sha256'] for page in manifest['pages'])})

    def test_version_2_replays_from_retained_bytes_only(self):
        candidate, bodies = self.capture()
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)
        with self.assertRaisesRegex(ValueError, 'INLABS Section 3 file'):
            replay(candidate['manifest'], {k: v for k, v in bodies.items() if k != self.source['sha256']})
        changed = deepcopy(candidate['manifest'])
        changed['inlabs']['parts'][1]['page'] = 40
        with self.assertRaisesRegex(ValueError, 'differs'):
            replay(changed, bodies)

    def test_the_act_must_be_the_listed_one(self):
        with self.assertRaisesRegex(ValueError, 'differs from the exact listing'):
            self.capture(id_materia='778')
        raw = inlabs_zip(edition='199')
        with self.assertRaisesRegex(ValueError, 'differs from the exact listing'):
            self.capture(raw=raw, sha256=digest(raw))
        with self.assertRaisesRegex(ValueError, 'INLABS Section 3 file'):
            self.capture(sha256='0' * 64)



@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class InlabsListedAct(unittest.TestCase):
    """An act listed from the INLABS file itself has no portal article, only the viewer of its first page."""
    setUp, fetch = InlabsContinuation.setUp, InlabsContinuation.fetch

    def capture(self):
        listed = PUBLICATION | {'publication_id': 'inlabs-777', 'id_materia': '777', 'url': viewer_url(DAY, 38),
                                'listing_url': self.source['url']}
        return capture_inlabs(listed, DAY, time.monotonic() + 30, self.fetch, self.source)

    def test_the_stored_manifest_replays_without_the_listing_idmateria(self):
        candidate, bodies = self.capture()
        manifest = candidate['manifest']
        self.assertNotIn('id_materia', manifest['listing'])
        self.assertEqual(replay(manifest, bodies), candidate)

    def test_the_inlabs_source_must_be_the_listed_act(self):
        candidate, bodies = self.capture()
        changed = deepcopy(candidate['manifest'])
        changed['inlabs']['id_materia'] = '778'
        with self.assertRaisesRegex(ValueError, 'differs from the exact listing'):
            replay(changed, bodies)
        changed = deepcopy(candidate['manifest'])
        changed['listing']['url'] = viewer_url(DAY, 39)
        with self.assertRaisesRegex(ValueError, 'INLABS listing identity'):
            replay(changed, bodies)

    def test_an_inlabs_listed_act_needs_its_version_2_source(self):
        candidate, bodies = self.capture()
        changed = deepcopy(candidate['manifest'])
        changed['version'] = 1
        del changed['inlabs']
        changed['article'] = changed['pages'][0]['receipt'] | {'url': PUBLICATION['url']}
        with self.assertRaisesRegex(ValueError, 'version 2 INLABS source'):
            replay(changed, bodies)


def signature_apart(raw=None, displaced=(SIGNATURE,)):
    """The printed page sets the signature apart from the body, after the next act has begun."""
    pages = InlabsContinuation('setUp')
    pages.setUp()
    raw = single_page_zip() if raw is None else raw
    pages.pdfs['38'] = pdf(38, [TITLE, *wrap(START.removeprefix(TITLE + ' ') + ' ' + FIRST_TEXT, width=95),
                                'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.', *displaced])
    pages.source |= {'raw': raw, 'sha256': digest(raw)}
    return pages


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class SignaturePrintedApart(unittest.TestCase):
    def test_a_signature_printed_on_the_same_page_closes_the_act(self):
        # Printed apart from the body, then out of order as a column-by-column table prints its words.
        out_of_order = ('PEREIRA Reitora', 'EDITAL Nº 13/2024 Outro edital.', 'MARIA DA SILVA')
        for displaced in ((SIGNATURE,), out_of_order):
            pages = signature_apart(displaced=displaced)
            candidate, bodies = pages.capture()
            manifest = candidate['manifest']
            with self.subTest(displaced=displaced):
                self.assertEqual((pages.fetched, manifest['page_count']), (['38'], 1))
                scope = manifest['pages'][0]['scope']
                self.assertTrue(scope['closure'])
                self.assertEqual(scope['article_stop'], len(tokens(candidate['article_text'])))
                self.assertEqual(replay(manifest, bodies), candidate)

    def test_the_act_continues_when_its_last_words_are_not_on_the_page(self):
        missing_a_word = ('MARIA DA SILVA', 'EDITAL Nº 13/2024 Outro edital.', 'Reitora')
        for displaced in ((), missing_a_word):
            pages = signature_apart(displaced=displaced)
            with self.subTest(displaced=displaced), self.assertRaisesRegex(ValueError, 'exact article'):
                pages.capture()
            self.assertEqual(pages.fetched, ['38', '39'])


SHARED = START.removeprefix(TITLE + ' ')
NEIGHBOUR = 'EDITAL Nº 13/2024'
NEIGHBOUR_TEXT = SHARED + ' Outro cargo do quadro administrativo com lotação na sede regional do órgão.'
OWN = 'O cargo exige formação em estatística aplicada e experiência comprovada de dois anos na área.'


def neighbour_zip(neighbour=True):
    """An act and a near-identical edital of the same issuer, printed at the top of the act's second page."""
    common = {'edition': '198', 'pub_date': '11/10/2024'}
    acts = {'530_20241011_1.xml': xml_article('777', 38, TITLE, f'<p class="identifica">{TITLE}</p>'
                                              f'<p>{SHARED} {OWN}</p><p>{NEXT_TEXT}</p>', **common)}
    if neighbour:
        acts['530_20241011_2.xml'] = xml_article('779', 39, NEIGHBOUR, f'<p class="identifica">{NEIGHBOUR}</p>'
                                                 f'<p>{NEIGHBOUR_TEXT}</p>', **common)
    return section_zip(acts)


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class NeighbouringActs(unittest.TestCase):
    def test_phrases_another_act_of_the_section_shares_anchor_nothing(self):
        pages = InlabsContinuation('setUp')
        pages.setUp()
        pages.pdfs = {'38': pdf(38, [TITLE, *wrap(SHARED + ' ' + OWN, width=95)]),
                      '39': pdf(39, [NEIGHBOUR, *wrap(NEIGHBOUR_TEXT, width=95), *wrap(NEXT_TEXT, width=92)])}
        raw = neighbour_zip()
        candidate, bodies = pages.capture(raw=raw, sha256=digest(raw))
        self.assertEqual((pages.fetched, candidate['manifest']['page_count']), (['38', '39'], 2))
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)
        # Without the neighbour in the section file, its copy of the shared text reads as this act's own.
        raw = neighbour_zip(neighbour=False)
        with self.assertRaisesRegex(ValueError, 'overlap'):
            pages.capture(raw=raw, sha256=digest(raw))



ROWS = (('1º', 'Ana Beatriz Souza', '9,5'), ('2º', 'Bruno Carvalho Lima', '8,7'), ('3º', 'Carla Mendes Rocha', '8,1'))
FINAL = 'O resultado final será homologado pela autoridade competente nesta mesma data de publicação.'


def table(rows=ROWS):
    """INLABS reads the table row by row."""
    return 'Classificação Nome Nota ' + ' '.join(' '.join(row) for row in rows)


def columns(rows=ROWS):
    """The printed page sets the same table column by column, so no phrase of the rows is printed as INLABS reads it."""
    return [' '.join(('Classificação', *(row[0] for row in rows))), ' '.join(('Nome', *(row[1] for row in rows))),
            ' '.join(('Nota', *(row[2] for row in rows)))]


def table_zip(parts):
    common = {'edition': '198', 'pub_date': '11/10/2024'}
    return section_zip({f'530_20241011_{number}.xml': xml_article('777', page, TITLE if number == 1 else '',
                                                                   text, **common)
                        for number, (page, text) in enumerate(parts, 1)})


def table_pages(raw, pdfs):
    pages = InlabsContinuation('setUp')
    pages.setUp()
    pages.pdfs |= pdfs
    pages.source |= {'raw': raw, 'sha256': digest(raw)}
    return pages


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class TablesInAnotherOrder(unittest.TestCase):
    def test_a_glyph_printed_apart_still_prints_the_closing_word(self):
        pages = signature_apart(displaced=('M ARIA DA SILVA PEREIRA Reitora',))
        candidate, bodies = pages.capture()
        self.assertEqual((pages.fetched, candidate['manifest']['page_count']), (['38'], 1))
        self.assertTrue(candidate['manifest']['pages'][0]['scope']['closure'])
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)

    def test_a_table_printed_apart_from_the_body_closes_the_act(self):
        raw = table_zip([(38, f'<p class="identifica">{TITLE}</p><p>{SHARED} {FIRST_TEXT}</p><p>{table()}</p>'
                              f'<p>{FINAL}</p><p>{SIGNATURE}</p>')])
        body = [TITLE, *wrap(SHARED + ' ' + FIRST_TEXT + ' ' + FINAL, width=95),
                'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.']
        pages = table_pages(raw, {'38': pdf(38, [*body, *columns(), SIGNATURE])})
        candidate, bodies = pages.capture()
        self.assertEqual((pages.fetched, candidate['manifest']['page_count']), (['38'], 1))
        self.assertEqual(replay(candidate['manifest'], bodies), candidate)
        # A row missing from the page leaves the act open, and the next page does not continue it.
        pages = table_pages(raw, {'38': pdf(38, [*body, *columns(ROWS[:2]), SIGNATURE])})
        with self.assertRaisesRegex(ValueError, 'exact article'):
            pages.capture()
        self.assertEqual(pages.fetched, ['38', '39'])

    def test_a_table_continued_in_another_order_closes_on_the_next_page(self):
        raw = table_zip([(38, f'<p class="identifica">{TITLE}</p><p>{SHARED} {FIRST_TEXT}</p>'),
                         (39, f'<p>{table()}</p><p>{SIGNATURE}</p>')])
        first = pdf(38, [TITLE, *wrap(SHARED + ' ' + FIRST_TEXT, width=95)])
        other = 'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.'
        pages = table_pages(raw, {'38': first, '39': pdf(39, [*columns(), SIGNATURE, other])})
        candidate, bodies = pages.capture()
        manifest = candidate['manifest']
        self.assertEqual((pages.fetched, manifest['page_count']), (['38', '39'], 2))
        opening, closing = (page['scope'] for page in manifest['pages'])
        self.assertEqual(closing['article_start'], opening['article_stop'])
        self.assertEqual(closing['article_stop'], len(tokens(candidate['article_text'])))
        self.assertTrue(closing['closure'])
        self.assertEqual(replay(manifest, bodies), candidate)
        # Every remaining word must be printed on the page that closes the act.
        pages = table_pages(raw, {'38': first, '39': pdf(39, [*columns(ROWS[::2]), SIGNATURE, other])})
        with self.assertRaisesRegex(ValueError, 'exact article'):
            pages.capture()

NAMES = ('Ana Beatriz Souza', 'Bruno Carvalho Lima', 'Carla Mendes Rocha', 'Daniel Alves Pinto', 'Elisa Moura Teles',
         'Fábio Nunes Prado', 'Gabriela Reis Costa', 'Henrique Dias Matos', 'Isabel Rocha Freire', 'João Pedro Farias')
LONG_ROWS = tuple((f'{rank}º', name, f'{9 - rank / 4:.2f}'.replace('.', ',')) for rank, name in enumerate(NAMES, 1))


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class TablePageBetweenPlacedPages(unittest.TestCase):
    """A table can fill a whole page column by column, so no phrase of it is printed as INLABS reads it."""
    raw = table_zip([(38, f'<p class="identifica">{TITLE}</p><p>{SHARED} {FIRST_TEXT}</p>'),
                     (39, f'<p>{table(LONG_ROWS)}</p>'), (40, f'<p>{FINAL}</p><p>{SIGNATURE}</p>')])
    first = pdf(38, [TITLE, *wrap(SHARED + ' ' + FIRST_TEXT, width=95)])
    last = pdf(40, [*wrap(FINAL, width=95), SIGNATURE, 'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital.'])

    def pages(self, middle):
        return table_pages(self.raw, {'38': self.first, '39': pdf(39, middle), '40': self.last})

    def test_the_page_between_owns_the_words_the_placed_pages_leave_between_them(self):
        pages = self.pages([line for column in columns(LONG_ROWS) for line in wrap(column, width=90)])
        candidate, bodies = pages.capture()
        manifest = candidate['manifest']
        self.assertEqual((pages.fetched, manifest['page_count']), (['38', '39', '40'], 3))
        opening, between, closing = (page['scope'] for page in manifest['pages'])
        self.assertEqual((between['article_start'], between['article_stop']),
                         (opening['article_stop'], closing['article_start']))
        self.assertFalse(between['closure'])
        self.assertTrue(closing['closure'])
        self.assertEqual(replay(manifest, bodies), candidate)

    def test_the_page_between_must_print_the_words_between_them(self):
        unrelated = wrap('Outro órgão publica o extrato do contrato de manutenção predial com vigência de doze '
                         'meses e valor global estimado conforme o processo administrativo em curso.', width=90)
        missing = [line for column in columns(LONG_ROWS[:3]) for line in wrap(column, width=90)]
        for middle in (unrelated, missing):
            pages = self.pages(middle)
            with self.subTest(middle=middle[0]), self.assertRaisesRegex(ValueError, 'establish its place|corroborate'):
                pages.capture()


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class TableClosingOverHeldPages(unittest.TestCase):
    """A closing table can fill two pages column by column, so neither page alone prints the rest of the act."""
    raw = table_zip([(38, f'<p class="identifica">{TITLE}</p><p>{SHARED} {FIRST_TEXT}</p>'),
                     (39, f'<p>{table(LONG_ROWS)}</p><p>{SIGNATURE}</p>')])
    first = pdf(38, [TITLE, *wrap(SHARED + ' ' + FIRST_TEXT, width=95)])

    def pages(self, last_rows):
        half = [line for column in columns(LONG_ROWS[:5]) for line in wrap(column, width=90)]
        rest = [line for column in columns(last_rows) for line in wrap(column, width=90)]
        return table_pages(self.raw, {'38': self.first, '39': pdf(39, half), '40': pdf(40, [
            *rest, SIGNATURE, 'EDITAL Nº 12/2024 Gestor de Tecnologia Distrital para outro órgão.'])})

    def test_the_last_held_page_closes_the_act(self):
        pages = self.pages(LONG_ROWS[5:])
        candidate, bodies = pages.capture()
        manifest = candidate['manifest']
        self.assertEqual((pages.fetched, manifest['page_count']), (['38', '39', '40'], 3))
        opening, middle, closing = (page['scope'] for page in manifest['pages'])
        end = len(tokens(candidate['article_text']))
        self.assertEqual([(scope['article_start'], scope['article_stop']) for scope in (middle, closing)],
                         [(opening['article_stop'], end)] * 2)
        self.assertEqual((middle['closure'], closing['closure']), (False, True))
        self.assertEqual(replay(manifest, bodies), candidate)

    def test_a_row_missing_from_the_held_pages_leaves_the_act_open(self):
        pages = self.pages(LONG_ROWS[5:-1])
        with self.assertRaisesRegex(ValueError, 'establish its place|exceeds the printed continuation'):
            pages.capture()


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
class AnchorsBeforeTheSection(unittest.TestCase):
    def test_a_manifest_bound_on_act_unique_phrases_still_replays(self):
        pages = InlabsContinuation('setUp')
        pages.setUp()
        # An act the pages never print shares this act's last sentences on its first page.
        raw = inlabs_zip({'530_20241011_5.xml': xml_article('780', 50, 'EDITAL Nº 14/2024',
                                                            f'<p>EDITAL Nº 14/2024 {FIRST_TEXT}</p>',
                                                            edition='198', pub_date='11/10/2024')})
        pages.source |= {'raw': raw, 'sha256': digest(raw)}
        before, bodies = pages.capture(section_anchors=False)
        after, _ = pages.capture()
        self.assertNotEqual(before['manifest']['pages'][0]['scope'], after['manifest']['pages'][0]['scope'])
        self.assertEqual(replay(before['manifest'], bodies), before)
        self.assertEqual(replay(after['manifest'], bodies), after)


if __name__ == '__main__':
    unittest.main()
