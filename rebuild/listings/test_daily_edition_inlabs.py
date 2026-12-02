"""The full-edital worker reading DOU text from INLABS: lookup, capture and waiting (step I4)."""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest
from unittest import skipUnless
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from rebuild.core.encoding import digest
from rebuild.listings import daily_edition, daily_edition_store as store, range_inlabs
from rebuild.listings.inlabs_link import lookup
from rebuild.listings import test_daily_dou_inlabs as fixtures
from rebuild.listings.test_daily_dou_inlabs import DAY, PUBLICATION, inlabs_zip

TODAY = datetime.now(ZoneInfo('America/Sao_Paulo')).date()


@skipUnless(os.getenv('DENTRO_TEST_INLABS_DSN'), 'Isolated PostgreSQL required')
class Inlabs(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_INLABS_DSN'], autocommit=True)
        self.db.execute('DELETE FROM public.dentro_iaia_daily_edition_intake')
        self.db.execute("DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id='test-dou'")
        for table in ('link', 'act', 'section', 'day'):
            self.db.execute(f'DELETE FROM public.dentro_iaia_inlabs_{table}')
        self.folder = TemporaryDirectory()
        self.bodies = Path(self.folder.name)
        self.raw = inlabs_zip()
        acts, unparsed = range_inlabs.parse(self.raw, DAY, 'DO3')
        receipt = {'url': 'https://inlabs.in.gov.br/index.php?p=2024-10-11&dl=2024-10-11-DO3.zip', 'status': 200,
                   'bytes': len(self.raw), 'sha256': digest(self.raw), 'retrieved_at': '2026-12-01T13:00:00+00:00'}
        range_inlabs.record_section(self.db, self.bodies, DAY, 'DO3', self.raw, receipt, acts, unparsed)
        range_inlabs.record_day(self.db, DAY, 'complete', ['DO3'])

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def link(self, state, identity=None):
        self.db.execute('''INSERT INTO public.dentro_iaia_inlabs_link (publication_day, publication_id, state, method,
            section, id_materia, candidates) VALUES (%s, '12345', %s, %s, %s, %s, 1)''',
            (DAY, state, 'heading' if identity else None, 'DO3' if identity else None, identity))

    def test_a_linked_act_returns_its_verified_section_file(self):
        self.link('linked', '777')
        state, source = lookup(self.db, self.bodies, DAY, '12345', today=DAY + timedelta(days=1))
        self.assertEqual((state, source['id_materia'], source['raw']), ('linked', '777', self.raw))
        (self.bodies / digest(self.raw)).write_bytes(self.raw + b'x')
        with self.assertRaisesRegex(ValueError, 'differs from its digest'):
            lookup(self.db, self.bodies, DAY, '12345', today=DAY)

    def test_pending_until_inlabs_has_the_day_and_the_link(self):
        recent = TODAY - timedelta(days=1)
        self.assertEqual(lookup(self.db, self.bodies, recent, '12345', today=TODAY)[0], 'pending')
        self.assertEqual(lookup(self.db, self.bodies, DAY, '12345', today=DAY + timedelta(days=1))[0], 'pending')

    def test_unlinked_after_a_complete_day_or_outside_the_window(self):
        self.link('ambiguous')
        self.assertEqual(lookup(self.db, self.bodies, DAY, '12345', today=DAY + timedelta(days=1)),
                         ('unlinked', 'INLABS link is ambiguous'))
        self.db.execute('DELETE FROM public.dentro_iaia_inlabs_link')
        self.assertEqual(lookup(self.db, self.bodies, DAY, '12345', today=DAY + timedelta(days=121)),
                         ('unlinked', 'outside the INLABS window'))

    @unittest.skipUnless(shutil.which('pdftotext'), 'Existing Poppler runtime required')
    def test_the_worker_captures_a_linked_edital_from_inlabs(self):
        self.link('linked', '777')
        pages = fixtures.InlabsContinuation('setUp')
        pages.setUp()
        work = {'source': 'dou', 'day': DAY, 'candidate': {'publication': PUBLICATION, 'publication_id': '12345'}}
        manifest, raw = daily_edition._adapter_capture(self.db, work, {'adapter': 'dou'}, None, pages.fetch,
                                                       self.bodies)
        self.assertEqual((manifest['version'], manifest['inlabs']['id_materia']), (2, '777'))
        self.assertEqual(pages.fetched, ['38', '39'])
        self.assertIn(digest(self.raw), raw)

    def test_an_act_inlabs_cannot_supply_is_held_without_the_article_page(self):
        self.link('ambiguous')
        work = {'source': 'dou', 'day': DAY, 'candidate': {'publication': PUBLICATION, 'publication_id': '12345'}}
        with self.assertRaisesRegex(ValueError, 'DOU text unavailable: outside the INLABS window'):
            daily_edition._adapter_capture(self.db, work, {'adapter': 'dou'}, None,
                                           lambda *a, **k: self.fail('no fetch'), self.bodies)

    def test_the_worker_waits_while_inlabs_may_still_publish(self):
        work = {'source': 'dou', 'day': TODAY, 'candidate': {'publication': PUBLICATION, 'publication_id': '12345'}}
        with self.assertRaises(daily_edition.InlabsPending):
            daily_edition._adapter_capture(self.db, work, {'adapter': 'dou'}, None, lambda *a, **k: self.fail('no fetch'),
                                           self.bodies)

    def test_waiting_keeps_the_attempts(self):
        self.db.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id, root_id, publication_day, attempt, input_digest, receipt_digest, payload)
            VALUES (%s, 'test-dou', %s, 1, %s, %s, %s)''', ('a' * 64, DAY, 'b' * 64, 'c' * 64, Jsonb({})))
        self.db.execute('''INSERT INTO public.dentro_iaia_daily_edition_intake (candidate_id, source_kind,
            publication_day, run_id, root_id, checkpoint_attempt, receipt_digest, candidate, attempts)
            VALUES (%s, 'dou', %s, %s, 'test-dou', 1, %s, %s, 2)''', ('d' * 64, DAY, 'a' * 64, 'c' * 64, Jsonb({})))
        job = store.claim(self.db)
        self.assertEqual(store.wait(self.db, job, 'Awaiting INLABS: day not read'), 'waiting')
        state, attempts, issue, lease, delay = self.db.execute('''SELECT state, attempts, issue, lease,
            next_attempt - clock_timestamp() FROM public.dentro_iaia_daily_edition_intake''').fetchone()
        self.assertEqual((state, attempts, issue, lease), ('discovered', 2, 'Awaiting INLABS: day not read', None))
        self.assertGreater(delay, timedelta(minutes=29))
        self.assertEqual(store.wait(self.db, job, 'again'), 'lease_lost')


if __name__ == '__main__':
    unittest.main()
