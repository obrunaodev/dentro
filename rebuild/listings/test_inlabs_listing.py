"""The DOU Section 3 listing built from INLABS, and the full-edital worker reading it."""
from datetime import date
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest import skipUnless

import psycopg
from psycopg.types.json import Jsonb

from rebuild.core.encoding import digest
from rebuild.listings import daily_edition, inlabs_listing, range_inlabs
from rebuild.listings import test_daily_dou_inlabs as fixtures
from rebuild.listings.test_daily_dou_inlabs import DAY, inlabs_zip
from rebuild.listings.test_range_inlabs import article, section_zip

URL = 'https://inlabs.in.gov.br/index.php?p=2024-10-11&dl=2024-10-11-DO3.zip'


class Rows(unittest.TestCase):
    def test_the_viewer_address_is_the_catalog_contract_one(self):
        self.assertEqual(inlabs_listing.viewer_url(date(2026, 11, 5), 21),
                         'https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess'
                         '&data=05%2F11%2F2026&jornal=530&pagina=21')

    def test_each_act_is_one_row_with_its_inlabs_identity(self):
        rows = inlabs_listing.rows(inlabs_zip(), DAY, {'url': URL})
        self.assertEqual([row['publication_id'] for row in rows], ['inlabs-777', 'inlabs-778'])
        first = rows[0]
        self.assertEqual((first['title'], first['section'], first['locator']),
                         (fixtures.TITLE, 'DO3', {'edition_number': '198', 'page': '38', 'pages': [38, 39]}))
        self.assertEqual((first['url'], first['listing_url']), (inlabs_listing.viewer_url(DAY, 38), URL))
        self.assertTrue(first['excerpt'].startswith(fixtures.TITLE))


@skipUnless(os.getenv('DENTRO_TEST_INLABS_DSN'), 'Isolated PostgreSQL required')
class Listing(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_INLABS_DSN'], autocommit=True)
        self.db.execute('DELETE FROM public.dentro_iaia_daily_edition_intake')
        self.db.execute('DELETE FROM public.dentro_iaia_inlabs_listing_read')
        self.db.execute('DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id IN (%s, %s)',
                        (inlabs_listing.ROOT, 'test-dou'))
        for table in ('link', 'act', 'section', 'day'):
            self.db.execute(f'DELETE FROM public.dentro_iaia_inlabs_{table}')
        self.folder = TemporaryDirectory()
        self.bodies = Path(self.folder.name)
        self.raw = inlabs_zip()
        self.store(DAY, self.raw)

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def store(self, day, raw, state='complete'):
        acts, unparsed = range_inlabs.parse(raw, day, 'DO3')
        receipt = {'url': URL, 'status': 200, 'bytes': len(raw), 'sha256': digest(raw),
                   'retrieved_at': '2026-12-01T13:00:00+00:00'}
        range_inlabs.record_section(self.db, self.bodies, day, 'DO3', raw, receipt, acts, unparsed)
        range_inlabs.record_day(self.db, day, state, ['DO3'])

    def payload(self, day=DAY):
        return self.db.execute('''SELECT payload FROM public.dentro_iaia_date_range_checkpoint
            WHERE root_id=%s AND publication_day=%s''', (inlabs_listing.ROOT, day)).fetchone()[0]

    def test_a_complete_day_is_listed_once_and_replays_from_its_file(self):
        self.assertEqual(inlabs_listing.record(self.db, self.bodies, DAY), 2)
        self.assertIsNone(inlabs_listing.record(self.db, self.bodies, DAY))
        payload = self.payload()
        self.assertEqual((payload['adapter'], payload['state'], payload['sections'][0]['sha256']),
                         ('dou_inlabs', 'checked', digest(self.raw)))
        self.assertEqual(set(inlabs_listing.replay(payload, self.bodies)), {'inlabs-777', 'inlabs-778'})
        changed = {**payload, 'publications': [{**payload['publications'][0], 'title': 'EDITAL Nº 99/2024'},
                                               *payload['publications'][1:]]}
        with self.assertRaisesRegex(ValueError, 'differs from its retained section file'):
            inlabs_listing.replay(changed, self.bodies)
        (self.bodies / digest(self.raw)).write_bytes(self.raw + b'x')
        with self.assertRaisesRegex(ValueError, 'differs from its listing'):
            inlabs_listing.replay(payload, self.bodies)
        (self.bodies / digest(self.raw)).unlink()
        with self.assertRaises(FileNotFoundError):
            inlabs_listing.replay(payload, self.bodies)

    def test_an_incomplete_day_is_not_listed(self):
        later = date(2024, 10, 14)
        self.store(later, section_zip({'a.xml': article('9', 3, 'EDITAL', '<p>x</p>', pub_date='14/10/2024')}),
                   state='incomplete')
        self.assertIsNone(inlabs_listing.record(self.db, self.bodies, later))

    def test_the_worker_reads_concurso_editais_once_and_skips_portal_ones(self):
        inlabs_listing.record(self.db, self.bodies, DAY)
        found = daily_edition._inlabs_discovery(self.db, self.bodies)
        self.assertEqual((found['read'], found['day']), (1, str(DAY)))
        candidate, source = self.db.execute('''SELECT candidate, source_kind
            FROM public.dentro_iaia_daily_edition_intake''').fetchone()
        self.assertEqual((source, candidate['publication_id'], candidate['gazette_url']),
                         ('dou', 'inlabs-777', inlabs_listing.viewer_url(DAY, 38)))
        self.assertIsNone(daily_edition._inlabs_discovery(self.db, self.bodies))
        # A day the portal listing covered is not read again, even for an act the linker could not match.
        self.db.execute('DELETE FROM public.dentro_iaia_daily_edition_intake')
        self.db.execute('DELETE FROM public.dentro_iaia_inlabs_listing_read')
        self.db.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id, root_id, publication_day, attempt, input_digest, receipt_digest, payload)
            VALUES (%s, 'test-dou', %s, 1, %s, %s, %s)''',
            ('a' * 64, DAY, 'b' * 64, 'c' * 64, Jsonb({'adapter': 'dou', 'publications': [{'publication_id': '1'}]})))
        found = daily_edition._inlabs_discovery(self.db, self.bodies)
        self.assertEqual((found['read'], found['state']), (0, 'portal_listed'))
        intake, = self.db.execute('SELECT count(*) FROM public.dentro_iaia_daily_edition_intake').fetchone()
        self.assertEqual(intake, 0)

    def test_an_unreadable_listing_is_recorded_unresolved(self):
        inlabs_listing.record(self.db, self.bodies, DAY)
        (self.bodies / digest(self.raw)).unlink()
        found = daily_edition._inlabs_discovery(self.db, self.bodies)
        self.assertEqual(found['state'], 'unresolved')
        self.assertEqual(self.db.execute('SELECT state FROM public.dentro_iaia_inlabs_listing_read').fetchone()[0],
                         'unresolved')

    @unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
    def test_an_inlabs_listed_edital_is_captured_against_its_printed_pages(self):
        inlabs_listing.record(self.db, self.bodies, DAY)
        payload = self.payload()
        row = inlabs_listing.replay(payload, self.bodies)['inlabs-777']
        candidate, = daily_edition._dou_candidates(payload)
        work = {'source': 'dou', 'day': DAY, 'candidate': candidate}
        daily_edition._verified_inlabs_listing(work, payload, self.bodies)
        pages = fixtures.InlabsContinuation('setUp')
        pages.setUp()
        manifest, raw = daily_edition._adapter_capture(self.db, work, payload, None, pages.fetch, self.bodies)
        self.assertEqual((manifest['version'], manifest['inlabs']['id_materia']), (2, '777'))
        self.assertEqual(manifest['listing']['url'], row['url'])
        self.assertEqual(pages.fetched, ['38', '39'])
        self.assertIn(digest(self.raw), raw)
        with self.assertRaisesRegex(ValueError, 'differs from the candidate'):
            daily_edition._verified_inlabs_listing({**work, 'candidate': {**candidate, 'publication': {
                **row, 'title': 'EDITAL Nº 99/2024'}}}, payload, self.bodies)
        with self.assertRaisesRegex(ValueError, 'page address'):
            daily_edition._adapter_capture(self.db, {**work, 'candidate': {**candidate, 'publication': {
                **row, 'url': inlabs_listing.viewer_url(DAY, 39)}}}, payload, None, pages.fetch, self.bodies)

    @unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
    def test_the_worker_captures_a_one_page_edital(self):
        raw = fixtures.single_page_zip()
        for table in ('link', 'act', 'section', 'day'):
            self.db.execute(f'DELETE FROM public.dentro_iaia_inlabs_{table}')
        self.store(DAY, raw)
        inlabs_listing.record(self.db, self.bodies, DAY)
        daily_edition._inlabs_discovery(self.db, self.bodies)
        work = daily_edition.store.claim(self.db)
        pages = fixtures.signature_apart(raw)

        class Storage:
            def ensure(self, body):
                return {'content_digest': digest(body)}

        with TemporaryDirectory() as directory:
            self.assertEqual(daily_edition._capture(self.db, work, None, Path(directory), Storage(), pages.fetch,
                                                    self.bodies), 'captured')
        state, manifest = self.db.execute('''SELECT state, manifest FROM public.dentro_iaia_daily_edition_intake
            WHERE candidate_id=%s''', (work['id'],)).fetchone()
        self.assertEqual((state, manifest['capture']['page_count'], pages.fetched), ('captured', 1, ['38']))


if __name__ == '__main__':
    unittest.main()
