"""Exercise the common reader-to-intake transaction against isolated PostgreSQL."""
from datetime import date
import os
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog.act_intake import _item
from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store, range_store, reader_intake
from rebuild.listings.source_url_registry import _record


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated PostgreSQL required')
class ReaderIntakeTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True)
        self.addCleanup(self.db.close)
        self.identity = uuid4().hex
        self.day = date(2040, 2, 12)
        self.scope = 'municipal:executive:27:2704302'
        url = 'https://diario.example.gov.br/' + self.identity
        profile = {'adapter': 'portal'}
        root = {'id': self.identity, 'scope': self.scope}
        self.target = {'root': root, 'profile': profile, 'url': url}
        self.inputs = digest(canonical([root, url, profile, self.day.isoformat()]))
        self.run = self.identity * 2
        self.payload = {'root': root, 'root_url': url, 'day': self.day.isoformat(), 'adapter': 'portal'}
        self.key = daily_store.enroll(self.db, 'range', self.identity, self.target, self.day)

    def save(self, payload, inputs=None):
        return range_store.commit(self.db, self.run, self.identity, self.day, 1,
                                  inputs or self.inputs, payload)

    def ordinals(self):
        return self.db.execute('''SELECT ordinal FROM public.dentro_iaia_official_act_intake
            WHERE run_id=%s ORDER BY ordinal''', (self.run,)).fetchall()

    def test_mixed_reader_offsets_replay_without_replacing_typed_jobs(self):
        page = {'url': self.target['url'] + '/edition.pdf', 'page': 1}
        payload = {**self.payload, 'official_acts': [{}], 'official_sinj_followups': [{}],
                   'publications': [page, dict(page), {**page, 'page': 2}]}
        _, _, checksum, saved = self.save(payload)
        self.assertEqual(saved['reader_publications'], [0, 2])
        self.assertEqual(_item(saved, checksum, 2, None), ('reader_publication', page))
        self.assertEqual(_item(saved, checksum, 3, None)[1]['page'], 2)
        self.assertEqual(self.save({**payload, 'publications': []})[2], checksum)
        self.assertEqual(self.ordinals(), [(0,), (1,), (2,), (3,)])

    def test_forged_offsets_roll_back_checkpoint_and_wrong_profile_has_no_jobs(self):
        payload = {**self.payload, 'publications': [{'url': self.target['url']}]}
        with self.assertRaisesRegex(ValueError, 'not trusted'):
            self.save({**payload, 'reader_publications': [0]})
        self.assertIsNone(range_store.previous(self.db, self.run, self.identity, self.day))
        self.assertNotIn('reader_publications', self.save(payload, inputs='b' * 64)[3])
        self.assertEqual(self.ordinals(), [])

    def test_whole_ciga_acts_coalesce_pages_and_keep_separate_versions_and_editions(self):
        pdf = dict(kind='ciga_original',pdf_kind='publisher_original_pdf',edition_page=None,
                   url=self.target['url']+'/act',doc_sha256='a'*64,page=1)
        shared = {**pdf,'pdf_kind':'publisher_signed_edition','edition_page':4}
        leads = [pdf,{**pdf,'page':2},{**pdf,'doc_sha256':'b'*64},shared,{**shared,'edition_page':5,'page':5}]
        _,_,_,saved = self.save({**self.payload,'publications':leads})
        self.assertEqual(saved['reader_publications'],[0,2,3,4])
        self.assertEqual(self.ordinals(),[(0,),(1,),(2,),(3,)])

    def test_replaced_publisher_or_disabled_schedule_cannot_publish(self):
        args = self.db, self.identity, self.day, self.inputs, self.payload
        url = self.target['url']
        _record(self.db, [self.scope], 'diario', self.identity, self.day, url, {'example': 1})
        self.assertEqual(reader_intake.verified_target(*args)['publisher_evidence'], {'example': 1})
        _record(self.db, [self.scope], 'diario', self.identity, self.day, url + '/new', {'example': 2})
        with self.db.transaction(), self.assertRaisesRegex(ValueError, 'No current verified'):
            reader_intake.verified_target(*args, lock=True)
        daily_store.set_enabled(self.db, self.key, False)
        with self.assertRaisesRegex(ValueError, 'disabled'):
            reader_intake.verified_target(*args)
