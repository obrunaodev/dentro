"""Where an act's words sit on one printed DOU page, from its native word order and boxes."""
import unittest

from rebuild.listings.daily_dou_page_scope import (CLOSURE, MAX_CLOSURE, PrintedScope, check_join, closing_phrase,
                                                   held_closure, printed_scope, printed_tokens, tokens,
                                                   unique_anchors, windows)

HEADING = 'EDITAL Nº 332/DICS/DAP/PROGEPE, DE 26 DE NOVEMBRO DE 2026'
BODY = ('O PRÓ-REITOR DE GESTÃO DE PESSOAS DA UNIVERSIDADE FEDERAL torna pública a retificação do edital do '
        'concurso público unificado para o magistério superior, permanecendo inalterados os demais itens.')
SIGNATURE = 'FELIPE CORDEIRO DE ALMEIDA'
OTHER = 'EDITAL DE CITAÇÃO processo de contratação com a empresa que se encontra em lugar incerto e não sabido.'


def line(y, text, x=36.0):
    """One printed line, each word in its own box."""
    words = []
    for word in text.split():
        words.append({'text': word, 'bbox': [x, y, x + 6 * len(word), y + 9]})
        x += 6 * len(word) + 4
    return words


def scope_of(article_text, lines, first=True, resume=None):
    words = [word for printed in lines for word in printed]
    article = tokens(article_text)
    lexemes, positions = printed_tokens(words)
    return printed_scope(article, unique_anchors(article), lexemes, positions, first, resume, words), words


class DisplacedHeading(unittest.TestCase):
    """The PDF can store a heading after the body printed right below it."""
    text = f'{HEADING} {BODY} {SIGNATURE}'

    def test_a_heading_stored_after_the_body_opens_the_act_from_above_it(self):
        found, words = scope_of(self.text, [line(20, OTHER), line(100, BODY), line(110, SIGNATURE),
                                            line(300, OTHER.replace('CITAÇÃO', 'NOTIFICAÇÃO')), line(89, HEADING)])
        self.assertTrue(found.closure)
        self.assertEqual((found.article_start, found.article_stop), (0, len(tokens(self.text))))
        heading_words = [index for index, word in enumerate(words) if word['bbox'][1] == 89]
        self.assertLessEqual(found.start, min(heading_words))
        self.assertGreaterEqual(found.stop, max(heading_words) + 1)

    def test_the_heading_must_sit_right_above_the_body_and_be_printed_once(self):
        for heading_lines in ([line(250, HEADING)], [line(89, HEADING, x=400)], [line(89, HEADING), line(400, HEADING)]):
            with self.subTest(heading=[word['bbox'][:2] for word in heading_lines[0][:1]]), \
                    self.assertRaisesRegex(ValueError, 'establish its place'):
                scope_of(self.text, [line(20, OTHER), line(100, BODY), line(110, SIGNATURE), *heading_lines])

    def test_a_centred_heading_may_start_right_of_the_body_first_word(self):
        found, _ = scope_of(self.text, [line(20, OTHER), line(100, BODY), line(110, SIGNATURE),
                                        line(300, OTHER.replace('CITAÇÃO', 'NOTIFICAÇÃO')), line(89, HEADING, x=80)])
        self.assertTrue(found.closure)
        self.assertEqual((found.article_start, found.article_stop), (0, len(tokens(self.text))))


TABLE = 'tecnico de laboratorio area biologia ensino superior completo curso tecnico na area de biologia 01'
OPENING = ('EDITAL Nº 437 DE 24 DE NOVEMBRO DE 2026 retificação do edital de abertura do concurso público '
           'conforme o quadro de vagas publicado pelo instituto federal')
LATER = ('passando o requisito do cargo a constar conforme segue ensino medio completo curso tecnico na area de '
         'biologia 01 01 NIDIA HERINGER')


class LonePhraseBeforeTheHeading(unittest.TestCase):
    """An earlier act's table on the first page can print eight words of this act's later text."""
    text = f'{OPENING} {LATER}'

    def test_a_lone_phrase_above_the_heading_does_not_extend_an_open_page(self):
        found, _ = scope_of(self.text, [line(20, f'EDITAL Nº 434 quadro de vagas {TABLE} NIDIA HERINGER'),
                                        line(100, OPENING)])
        self.assertFalse(found.closure)
        self.assertEqual((found.article_start, found.article_stop), (0, len(tokens(OPENING))))

    def test_a_run_of_phrases_above_the_heading_still_places_words(self):
        # Nine words in order give two overlapping phrases: printed text of this act, not a coincidence.
        run = 'a constar conforme segue ensino medio completo curso tecnico'
        found, _ = scope_of(self.text, [line(20, f'EDITAL Nº 434 quadro {run} NIDIA'), line(100, OPENING)])
        later = tokens(self.text)
        self.assertEqual(found.article_stop, len(tokens(OPENING)) + later[len(tokens(OPENING)):].index('tecnico') + 1)


def distinct(count, prefix):
    """Words no other text in these tests holds."""
    letters = 'abcdefghijklmnopqrstuvwxyz'
    return ' '.join(prefix + letters[i // 26 % 26] + letters[i % 26] for i in range(count))


class AnchorsBeyondOnePage(unittest.TestCase):
    """A summary table can print a later clause's list of cities in the same order."""
    opening = f'EDITAL DE ABERTURA Nº 2 DE 2 DE DEZEMBRO DE 2026 {distinct(60, "corpo")}'
    cities = 'aguas lindas de goias anapolis aparecida de goiania cidade de goias formosa'
    text = f'{opening} {distinct(400, "meio")} {cities} {distinct(40, "fim")}'

    def test_a_phrase_further_into_the_act_than_two_pages_hold_does_not_extend_the_page(self):
        body = self.opening.split()
        found, _ = scope_of(self.text, [line(100, ' '.join(body[:40])), line(110, self.cities),
                                        line(120, ' '.join(body[40:]))])
        self.assertFalse(found.closure)
        self.assertEqual((found.article_start, found.article_stop), (0, len(tokens(self.opening))))


SHARED = ('homologação do resultado do concurso público para professor do magistério superior o pró-reitor de '
          'gestão de pessoas resolve homologar o resultado final conforme especificado a seguir unidade setor')
SIBLING_ROWS = {
    61: 'centro de ciencias engenharia de software doutorado 40h 01 ac rodrigo lima legenda ampla concorrencia',
    62: 'centro de ciencias sistemas de informacao doutorado 40h 01 ac paula souza legenda ampla concorrencia'}


def sibling(number, rows=None):
    return f'EDITAL Nº {number} DE 2 DE DEZEMBRO DE 2026 {SHARED} {rows or SIBLING_ROWS[number]} MARIO PACHECO'


class ShortActWithASibling(unittest.TestCase):
    """Two short acts can share every phrase but the heading, each printing its table in another order."""

    def scope(self, printed):
        article, other = tokens(sibling(61)), tokens(sibling(62))
        words = [word for row in printed for word in row]
        lexemes, positions = printed_tokens(words)
        return printed_scope(article, unique_anchors(article, (other,)), lexemes, positions, True, None, words)

    def test_the_words_from_the_heading_on_are_exactly_the_act(self):
        reordered = ' '.join(reversed(SIBLING_ROWS[61].split()))
        found = self.scope([line(20, OTHER), line(100, sibling(61, reordered)), line(110, sibling(62))])
        self.assertTrue(found.closure)
        self.assertEqual((found.article_start, found.article_stop), (0, len(tokens(sibling(61)))))
        self.assertEqual(found.print_stop - found.print_start, len(tokens(sibling(61))))

    def test_a_word_the_act_lacks_in_the_span_does_not_close_it(self):
        reordered = ' '.join(reversed(SIBLING_ROWS[61].replace('rodrigo', 'roberto').split()))
        with self.assertRaisesRegex(ValueError, 'establish its place'):
            self.scope([line(20, OTHER), line(100, sibling(61, reordered)), line(110, sibling(62))])


PRESIDENT = ('ELIANA PERES TORELLY Subprocuradora-Geral da RepúblicaPresidente da Comissão do Concurso Público '
             'para Provimento de Cargos de Analista e de Técnico do Ministério Público da União')
REPEATED_BODY = ('A SECRETÁRIA-GERAL, PRESIDENTE DA COMISSÃO DO CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS DE ANALISTA '
                 'E DE TÉCNICO DO MINISTÉRIO PÚBLICO DA UNIÃO, torna pública a inclusão do candidato no resultado final '
                 'do concurso, conforme a decisão judicial transitada em julgado.')


class RepeatedEnding(unittest.TestCase):
    """The last twelve words of an act can also sit earlier in it, or end a neighbouring act of the section."""

    def test_the_ending_grows_until_the_act_holds_it_once(self):
        article = tokens(f'EDITAL Nº 77 {REPEATED_BODY} {PRESIDENT}')
        closing = closing_phrase(article)
        self.assertGreater(len(closing), CLOSURE)
        self.assertEqual(sum(phrase == closing for _, phrase in windows(article, len(closing))), 1)
        self.assertEqual(closing_phrase(tokens(f'EDITAL Nº 77 {BODY} {SIGNATURE}')),
                         tokens(f'{BODY} {SIGNATURE}')[-CLOSURE:])

    def test_an_ending_the_act_repeats_beyond_the_limit_is_refused(self):
        row = ' '.join(f'linha {number}' for number in range(MAX_CLOSURE))
        with self.assertRaisesRegex(ValueError, 'Unique closing phrase'):
            closing_phrase(tokens(f'EDITAL Nº 5 tabela {row} repetida {row}'))

    def test_another_act_with_the_same_ending_lengthens_it_only_when_a_longer_one_differs(self):
        article = tokens(f'EDITAL Nº 45 prorrogado o concurso da área de Jornalismo {BODY} {SIGNATURE}')
        twin = tokens(f'EDITAL Nº 44 prorrogado o concurso da área de Medicina {BODY} {SIGNATURE}')
        self.assertEqual(closing_phrase(article, [twin]), tokens(f'Jornalismo {BODY} {SIGNATURE}'))
        # Acts that share more than MAX_CLOSURE final words keep the act's own ending.
        shared = f'{BODY} {ROWS} {SIGNATURE}'
        article = tokens(f'EDITAL Nº 45 {shared}')
        self.assertEqual(closing_phrase(article, [tokens(f'EDITAL Nº 46 {shared}')]), article[-CLOSURE:])

    def test_the_printed_ending_may_split_a_word_inlabs_joins(self):
        text = f'EDITAL Nº 77 {REPEATED_BODY} {PRESIDENT}'
        printed = [line(100, 'EDITAL Nº 77'), line(110, REPEATED_BODY), line(130, OTHER),
                   line(300, PRESIDENT.replace('RepúblicaPresidente', 'República Presidente'))]
        found, _ = scope_of(text, printed)
        self.assertTrue(found.closure)
        self.assertEqual(found.article_stop, len(tokens(text)))

    def test_a_twin_printed_above_does_not_end_the_act(self):
        mine = f'EDITAL Nº 45 prorrogado o concurso da área de Jornalismo {BODY} {SIGNATURE}'
        twin = f'EDITAL Nº 44 prorrogado o concurso da área de Medicina {BODY} {SIGNATURE}'
        printed = [line(20, twin), line(100, mine)]
        words = [word for printed_line in printed for word in printed_line]
        article = tokens(mine)
        lexemes, positions = printed_tokens(words)
        with self.assertRaisesRegex(ValueError, 'unambiguously'):
            printed_scope(article, unique_anchors(article, [tokens(twin)]), lexemes, positions, True, None, words)
        found = printed_scope(article, unique_anchors(article, [tokens(twin)]), lexemes, positions, True, None, words,
                              closing_phrase(article, [tokens(twin)]))
        self.assertTrue(found.closure)
        self.assertGreaterEqual(found.print_start, len(tokens(twin)))


ROWS = ' '.join(f'inscrição {number} candidato {name} nota {number % 7}' for number, name in enumerate(
    ('Ana', 'Bruno', 'Carla', 'Daniel', 'Elisa', 'Fábio', 'Gabriela', 'Henrique', 'Isabel', 'João'), 1))


def placed(article_start, article_stop, print_start, print_stop):
    return PrintedScope(article_start, article_stop, print_start, print_stop, 0, 0, False)


class JoinsAcrossAPageBreak(unittest.TestCase):
    article = tokens(f'{HEADING} {BODY} {ROWS} {SIGNATURE}')

    def test_a_block_repeated_whole_across_the_break_continues_the_act(self):
        stop, repeat = len(tokens(f'{HEADING} {BODY} {ROWS}')), 20
        left_words = (*tokens(OTHER), *self.article[:stop])
        right_words = (*self.article[stop - repeat:], *tokens(OTHER))
        left = placed(0, stop, len(tokens(OTHER)), len(left_words))
        right = placed(stop - repeat, len(self.article), 0, len(self.article) - stop + repeat)
        check_join(self.article, left, left_words, right, right_words)
        # A repeat that is not printed whole on both sides, or that does not go on, still contradicts the order.
        broken = (*right_words[:5], 'outra', *right_words[6:])
        with self.assertRaisesRegex(ValueError, 'overlap'):
            check_join(self.article, left, left_words, right, broken)
        with self.assertRaisesRegex(ValueError, 'overlap'):
            check_join(self.article, left, left_words, placed(stop - repeat, stop, 0, repeat), right_words)
        short = (*self.article[stop - 7:], *tokens(OTHER))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            check_join(self.article, left, left_words, placed(stop - 7, len(self.article), 0, len(short)), short)

    def test_gap_rows_printed_inside_the_anchored_run_corroborate_it(self):
        body, rows = len(tokens(f'{HEADING} {BODY}')), tokens(ROWS)
        # The left page prints the rows out of order among its anchored words, and nothing after them.
        left_words = (*self.article[:body // 2], *rows[::-1], *self.article[body // 2:body])
        right_words = tokens(SIGNATURE)
        left = placed(0, body, 0, len(left_words))
        right = placed(body + len(rows), len(self.article), 0, len(right_words))
        check_join(self.article, left, left_words, right, right_words)
        with self.assertRaisesRegex(ValueError, 'corroborate'):
            check_join(self.article, left, (*self.article[:body // 2], *rows[: len(rows) // 2],
                                            *self.article[body // 2:body]), right, right_words)


class TableClosingOverHeldPages(unittest.TestCase):
    def test_held_pages_with_the_last_placed_page_tail_print_every_remaining_word(self):
        article = tokens(f'{HEADING} {BODY} {ROWS} {SIGNATURE}')
        resume, rows = len(tokens(f'{HEADING} {BODY}')), tokens(ROWS)
        tail, first, second = rows[:6], rows[6:40][::-1], (*rows[40:][::-1], *tokens(SIGNATURE), *tokens(OTHER))
        self.assertTrue(held_closure(article, resume, tail, (first, second)))
        self.assertFalse(held_closure(article, resume, (), (first, second)))
        self.assertFalse(held_closure(article, resume, tail, (first,)))


if __name__ == '__main__':
    unittest.main()
