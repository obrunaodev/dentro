from datetime import datetime, timezone
import unittest

from tools.opening_recall import edital_key, evaluate, load_controls, scope_of


AS_OF = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)
CONTROL = dict(id='a', level='municipal', uf='SP', issuer='Prefeitura Municipal de Adolfo', ibge='3500204',
               municipality='Adolfo', power='executivo', edital='01/2026',
               original_url='https://dosp.test/adolfo/ed-1376.pdf', published_on='2026-11-18',
               deadline='2026-12-21T16:00:00-03:00')
ITEM = dict(contest_id='c1', institution='Prefeitura Municipal de Adolfo', match='confirmed',
            acts=[dict(kind='edital', identifier='1/2026', source_url='https://other.test/x.pdf')])
STATE = dict(id='st', level='state', uf='AM', power='defensoria', issuer='Defensoria Pública do Estado do Amazonas',
             edital='1/2026', original_url='https://dpe.test/e.pdf', published_on='2026-11-01',
             deadline='2026-12-07T23:59:00-04:00')
COVERAGE = [['municipal:executive:35:3500204', 'Adolfo', 'SP', 'checked']]


class OpeningRecallTest(unittest.TestCase):
    def test_edital_numbers_ignore_padding_and_suffixes(self):
        self.assertEqual(edital_key('001/2026'), ('1', '2026'))
        self.assertEqual(edital_key('1/2026 - 2ª retificação'), ('1', '2026'))
        self.assertEqual(edital_key('1.1/2026'), ('1.1', '2026'))
        self.assertIsNone(edital_key('Edital sem número'))

    def test_controls_come_from_every_section_with_deadlines(self):
        reference = {'method': 'x', 'openings': [CONTROL], 'prior': [dict(CONTROL, id='b')],
                     'nonopenings': [{'municipality': 'Aguaí', 'reason': 'call'}], 'limitations': ['text']}
        self.assertEqual([(c['id'], c['section']) for c in load_controls(reference)],
                         [('a', 'openings'), ('b', 'prior')])
        with self.assertRaises(ValueError):
            load_controls({'openings': [dict(CONTROL, edital='')]})
        with self.assertRaises(ValueError):
            load_controls({'openings': [CONTROL, CONTROL]})
        excluded = dict(CONTROL, id='x', eligible=False, ibge=None)
        self.assertEqual([c['id'] for c in load_controls({'s': [excluded, CONTROL]})], ['a'])
        state = dict(STATE)
        self.assertEqual(load_controls({'s': [state]})[0]['id'], 'st')

    def test_visible_by_city_and_edital_number(self):
        case, = evaluate([dict(CONTROL, section='openings')], [ITEM], COVERAGE, AS_OF)['cases']
        self.assertTrue(case['visible'])
        self.assertEqual(case['lanes'], ['confirmed'])
        self.assertIsNone(case['loss_stage'])

    def test_same_number_in_another_city_is_not_a_match(self):
        other = dict(ITEM, institution='Prefeitura Municipal de Birigui')
        result = evaluate([dict(CONTROL, section='openings')], [other], COVERAGE, AS_OF)
        self.assertFalse(result['cases'][0]['visible'])
        self.assertEqual(result['misses_by_loss_stage'], {'after_route_check': 1})

    def test_exact_original_url_matches_without_name(self):
        item = dict(ITEM, institution='Município X', acts=[dict(kind='publicacao', identifier='?',
                                                                source_url=CONTROL['original_url'])])
        self.assertTrue(evaluate([dict(CONTROL, section='s')], [item], COVERAGE, AS_OF)['cases'][0]['visible'])

    def test_closed_controls_leave_the_open_denominator(self):
        closed = dict(CONTROL, id='z', deadline='2026-11-20T16:00:00-03:00', section='s')
        result = evaluate([closed, dict(CONTROL, section='s')], [], [], AS_OF)
        self.assertEqual((result['controls'], result['open_controls'], result['visible_while_open']), (2, 1, 0))
        self.assertEqual(result['misses_by_loss_stage'], {'unknown': 1})

    def test_two_public_contests_for_one_opening_are_duplicates(self):
        result = evaluate([dict(CONTROL, section='s')], [ITEM, dict(ITEM, contest_id='c2')], COVERAGE, AS_OF)
        self.assertEqual(result['duplicates'], ['a'])

    def test_scopes_follow_the_coverage_map(self):
        self.assertEqual(scope_of(STATE), 'state:independent:13:-')
        self.assertEqual(scope_of(dict(STATE, level='federal', power='judiciario')), 'federal:judiciary:-:-')
        self.assertEqual(scope_of(CONTROL), 'municipal:executive:35:3500204')

    def test_non_municipal_issuer_needs_most_name_words(self):
        item = dict(ITEM, institution='Defensoria Pública do Amazonas')
        other = dict(ITEM, institution='Defensoria Pública do Estado do Pará')
        result = evaluate([dict(STATE, section='s')], [item, other], [], AS_OF)
        self.assertEqual(result['cases'][0]['contest_ids'], ['c1'])
        self.assertEqual(result['open_by_level'], {'state': {'open': 1, 'visible': 1}})


if __name__ == '__main__':
    unittest.main()
