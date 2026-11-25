"""Exercise the common queue boundary for independently derived directory children."""
from datetime import date
import os
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store, range_store, reader_intake
from rebuild.listings.member_channels import institution_id


@skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'isolated migrated PostgreSQL required')
class ReaderLineageTests(TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True)
        self.addCleanup(self.db.close)
        self.day, self.window = date(2040, 3, 1), ['2040-03-01', '2040-03-07']
        self.url = 'https://diario.example.gov.br/'
        self.parent = {'id': 'parent-' + uuid4().hex, 'kind': 'institution_directory',
                       'branch': 'executive', 'scope': 'municipal:executive:27:2704302'}

    def parent_receipt(self, profile, contents):
        target = {'root': self.parent, 'url': self.url, 'profile': profile}
        parent_id = self.parent['id']
        daily_store.enroll(self.db, 'range', parent_id, target, self.day)
        payload = {**contents, 'root': self.parent, 'root_url': self.url, 'day': self.day.isoformat(),
                   'adapter': 'portal', 'state': 'checked', 'window': self.window}
        inputs = digest(canonical([self.parent, self.url, profile, self.day.isoformat()]))
        run = uuid4().hex * 2
        _, _, receipt, _ = range_store.commit(self.db, run, parent_id, self.day, 1, inputs, payload)
        return (run, parent_id), receipt

    def assert_link_and_refuse_forgery(self, parent, receipt, child_id, url, context):
        root = {**self.parent, 'id': child_id, 'kind': 'institution_portal'}
        profile = {'adapter': 'portal', **context}
        inputs = digest(canonical([root, url, profile, self.day.isoformat()]))
        lead = {'url': url + '/edital'}
        payload = {**context, 'root': root, 'root_url': url, 'adapter': 'portal', 'day': self.day.isoformat(),
                   'window': self.window, 'publications': [lead, dict(lead)]}

        def store(body, run):
            return range_store.commit(self.db, run, child_id, self.day, 1, inputs, body,
                                      parent=parent, child_profile=profile)

        run = uuid4().hex * 2
        _, _, _, saved = store(payload, run)
        self.assertEqual(store(payload, run)[3], saved)
        queued = self.db.execute('SELECT ordinal,state FROM public.dentro_iaia_official_act_intake '
                                 'WHERE run_id=%s', (run,)).fetchall()
        self.assertEqual(queued, [(0, 'pending')])
        self.assertEqual(saved['reader_publications'], [0])
        self.assertEqual(saved['reader_parent']['receipt_digest'], receipt)
        with self.assertRaisesRegex(ValueError, 'original-act qualification'):
            reader_intake.verified_target(self.db, child_id, self.day, inputs, saved)
        with self.assertRaisesRegex(ValueError, 'outside the verified parent roster'):
            store({**payload, 'root_url': 'https://unrelated.example/'}, uuid4().hex * 2)
        with self.assertRaisesRegex(ValueError, 'not trusted'):
            store({**payload, 'reader_parent': saved['reader_parent']}, uuid4().hex * 2)

    def test_member_requires_exact_enrolled_roster(self):
        member = {'name': 'Institution', 'url': self.url + 'institution', 'native_key': '1'}
        coverage = {'url': self.url, 'sha256': 'c' * 64, 'members': [member]}
        parent, receipt = self.parent_receipt({'adapter': 'portal', 'member_discovery': {'mode': 'directory'}},
                                              {'directory_coverage': coverage})
        context = {'member_source': {'directory_root': parent[1], 'directory_url': self.url,
                   'directory_sha256': coverage['sha256'], 'directory_receipt': receipt,
                   'member_url': member['url'], 'member_name': member['name']}}
        self.assert_link_and_refuse_forgery(parent, receipt, institution_id(parent[1], member), member['url'], context)

    def test_gallery_requires_exact_enrolled_candidate(self):
        archive, gallery = self.url + 'arquivo', self.url + 'galeria'
        collection = {'url': archive, 'sha256': 'c' * 64, 'candidates': [['Edital 3', gallery]]}
        profile = {'adapter': 'portal', 'active_index_family': 'mg', 'institution_scope': self.url}
        parent, receipt = self.parent_receipt(profile, {'gallery_roster': collection})
        context = {'gallery': {'url': gallery, 'titles': ['Edital 3'], 'roster_receipt': receipt,
                               'archive_url': archive, 'archive_sha256': collection['sha256'],
                               'institution_scope': self.url}}
        self.assert_link_and_refuse_forgery(parent, receipt, 'mg-gallery-' + digest(canonical([parent[1], gallery])),
                                           self.url, context)
