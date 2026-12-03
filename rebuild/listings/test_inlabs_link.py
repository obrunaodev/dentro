from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import skipUnless

import psycopg
from psycopg.types.json import Jsonb

from rebuild.listings import range_inlabs as inlabs
from rebuild.listings.inlabs_link import link_day, match
from rebuild.listings.test_range_inlabs import article, section_zip

DAY = date(2026, 11, 25)


def act(identity, page, heading, *, section='DO3', edition='221', art_type='Edital', issuer='Ministério/FINEP',
        lead='', pages=None):
    return {'section': section, 'id_materia': identity, 'edition': edition, 'pages': pages or [page],
            'art_type': art_type, 'issuer': issuer, 'heading': heading, 'lead': lead}


def row(publication, page, title, *, section='DO3', edition='221', kind='Edital', issuer='Ministério/FINEP',
        excerpt=''):
    return {'publication_id': publication, 'section': section, 'title': title, 'issuer': issuer,
            'publication_type': kind, 'excerpt': excerpt, 'locator': {'edition_number': edition, 'page': str(page)}}


class Matching(unittest.TestCase):
    def test_a_unique_heading_on_the_page_links(self):
        acts = [act('1', 21, 'EDITAL Nº 1/2026'), act('2', 21, 'EDITAL Nº 2/2026')]
        self.assertEqual(match(row('700', 21, 'Edital nº 1/2026'), acts)[:2], ('linked', 'heading'))

    def test_type_and_issuer_link_when_the_heading_differs(self):
        acts = [act('1', 21, 'EXTRATO', art_type='Extrato de Contrato', issuer='A/B'), act('2', 21, 'AVISO')]
        state, method, found, _ = match(row('700', 21, 'Extrato de contrato nº 9', kind='Extrato de Contrato',
                                            issuer='A/B'), acts)
        self.assertEqual((state, method, found['id_materia']), ('linked', 'type_issuer', '1'))

    def test_the_excerpt_breaks_a_tie_of_identical_headings(self):
        acts = [act('1', 163, 'Despacho', lead='Despacho O Diretor resolve aprovar o plano A'),
                act('2', 163, 'Despacho', lead='Despacho O Diretor resolve negar o recurso B')]
        state, method, found, candidates = match(row('700', 163, 'Despacho',
                                                     excerpt='Despacho O Diretor resolve negar o recurso'), acts)
        self.assertEqual((state, method, found['id_materia'], candidates), ('linked', 'excerpt', '2', 2))

    def test_the_whole_excerpt_breaks_a_tie_the_first_twenty_words_leave(self):
        opening = ('EDITAL DE 18 DE NOVEMBRO DE 2026 CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS DE PROFESSOR DO '
                   'MAGISTÉRIO SUPERIOR DA UNIVERSIDADE FEDERAL DO CEARÁ ADITIVO Nº {} AO EDITAL Nº {}/2026/CCV/UFC '
                   'O REITOR DA UNIVERSIDADE FEDERAL DO CEARÁ torna público o aditivo')
        title = 'EDITAL DE 18 DE NOVEMBRO DE 2026'
        acts = [act('6', 49, title, lead=opening.format(6, 48)), act('1', 49, title, lead=opening.format(1, 52))]
        # The portal cuts its excerpt mid-word ("CEAR"), so its last word is not compared.
        for number, edital, expected in ((6, 48, '6'), (1, 52, '1')):
            excerpt = opening.format(number, edital)[:-12]
            state, method, found, _ = match(row('700', 49, title, excerpt=excerpt), acts)
            self.assertEqual((state, method, found['id_materia']), ('linked', 'excerpt', expected))
        # Twenty words or fewer still leave identical openings ambiguous.
        short = ' '.join(opening.split()[:21])
        self.assertEqual(match(row('700', 49, title, excerpt=short), acts)[0], 'ambiguous')

    def test_identical_heading_and_opening_stay_ambiguous(self):
        acts = [act('1', 123, 'PAUTA DE JULGAMENTO', lead='Pauta da sessão'),
                act('2', 123, 'PAUTA DE JULGAMENTO', lead='Pauta da sessão')]
        self.assertEqual(match(row('700', 123, 'PAUTA DE JULGAMENTO', excerpt='Pauta da sessão'), acts)[0],
                         'ambiguous')

    def test_no_act_on_the_page_is_unmatched(self):
        self.assertEqual(match(row('700', 9, 'X'), [act('1', 21, 'X')])[0], 'unmatched')

    def test_extra_editions_match_by_section_family_and_edition(self):
        acts = [act('1', 2, 'RESOLUÇÃO Nº 5', section='DO1E', edition='221-A'), act('2', 2, 'RESOLUÇÃO Nº 5',
                                                                               section='DO1', edition='221')]
        state, _, found, _ = match(row('700', 2, 'RESOLUÇÃO Nº 5', section='DO1_EXTRA_A', edition='221-A'), acts)
        self.assertEqual((state, found['id_materia']), ('linked', '1'))

    def test_a_row_on_a_later_page_of_a_split_act_still_links(self):
        acts = [act('1', 128, 'EDITAL Nº 1', pages=[128, 130])]
        self.assertEqual(match(row('700', 130, 'EDITAL Nº 1'), acts)[0], 'linked')


@skipUnless(os.getenv('DENTRO_TEST_INLABS_DSN'), 'Isolated PostgreSQL required')
class Linking(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_INLABS_DSN'], autocommit=True)
        for table in ('link', 'act', 'section', 'day'):
            self.db.execute(f'DELETE FROM public.dentro_iaia_inlabs_{table}')
        self.db.execute('DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s', ('test-dou',))
        self.folder = TemporaryDirectory()
        raw = section_zip({
            'a.xml': article('11', 21, 'EDITAL Nº 1/2026', '<p>EDITAL Nº 1/2026</p><p>Abertura da chamada.</p>'),
            'b.xml': article('12', 163, 'Despacho', '<p>Despacho</p><p>O Diretor resolve aprovar o plano.</p>',
                             art_type='Despacho'),
            'c.xml': article('13', 163, 'Despacho', '<p>Despacho</p><p>O Diretor resolve negar o recurso.</p>',
                             art_type='Despacho'),
        })
        acts, unparsed = inlabs.parse(raw, DAY, 'DO3')
        inlabs.record_section(self.db, Path(self.folder.name), DAY, 'DO3', raw,
                              {'url': 'u', 'status': 200, 'bytes': len(raw), 'sha256': 's', 'retrieved_at': 't'},
                              acts, unparsed)

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def listing(self, rows, *, run='a'):
        self.db.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id, root_id, publication_day, attempt, input_digest, receipt_digest, payload)
            VALUES (%s, 'test-dou', %s, 1, %s, %s, %s)''',
            (run * 64, DAY, 'b' * 64, 'c' * 64, Jsonb({'adapter': 'dou', 'publications': rows})))

    def links(self):
        return {publication: (state, identity) for publication, state, identity in self.db.execute(
            'SELECT publication_id, state, id_materia FROM public.dentro_iaia_inlabs_link WHERE publication_day=%s',
            (DAY,))}

    def test_rows_are_linked_by_heading_or_excerpt_and_the_rest_recorded(self):
        self.listing([row('701', 21, 'EDITAL Nº 1/2026'),
                      row('702', 163, 'Despacho', kind='x', excerpt='Despacho O Diretor resolve negar o recurso'),
                      row('703', 99, 'Portaria')])
        self.assertEqual(link_day(self.db, DAY), {'linked': 2, 'unmatched': 1})
        self.assertEqual(self.links(), {'701': ('linked', '11'), '702': ('linked', '13'), '703': ('unmatched', None)})

    def test_two_rows_claiming_one_act_are_both_ambiguous(self):
        self.listing([row('701', 21, 'EDITAL Nº 1/2026'), row('709', 21, 'EDITAL Nº 1/2026')])
        link_day(self.db, DAY)
        self.assertEqual(self.links(), {'701': ('ambiguous', None), '709': ('ambiguous', None)})

    def test_a_linked_row_is_final_and_a_later_claim_does_not_take_its_act(self):
        self.listing([row('701', 21, 'EDITAL Nº 1/2026')])
        link_day(self.db, DAY)
        self.listing([row('709', 21, 'EDITAL Nº 1/2026')], run='d')
        link_day(self.db, DAY)
        self.assertEqual(self.links()['701'], ('linked', '11'))
        self.assertEqual(self.links()['709'], ('ambiguous', None))

    def test_a_day_without_acts_records_nothing(self):
        self.listing([row('701', 21, 'EDITAL Nº 1/2026')])
        self.assertEqual(link_day(self.db, date(2026, 11, 24)), {})


if __name__ == '__main__':
    unittest.main()
