"""Where an act's words sit on one printed DOU page, from its native word order and boxes."""
import unittest

from rebuild.listings.daily_dou_page_scope import printed_scope, printed_tokens, tokens, unique_anchors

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


if __name__ == '__main__':
    unittest.main()
