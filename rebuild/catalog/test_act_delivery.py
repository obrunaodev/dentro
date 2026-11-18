"""Verify transactional public revisions, replay and isolation of rejected acquisitions."""
from copy import deepcopy
import os
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class ActDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.connection = psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True)
        self.addCleanup(self.connection.close)
        self.enterContext(self.connection.transaction(force_rollback=True))

    def test_replay_and_cited_change_share_one_id_and_two_sequences(self):
        first = evidence(uuid4().hex)
        first['facts'] = {'private_extraction_detail':'local'}
        recorded = publish_act(self.connection,first)
        replay = publish_act(self.connection,first)
        self.assertEqual((recorded['sequence'],recorded['contest_id']), (replay['sequence'],replay['contest_id']))
        opening = evidence(uuid4().hex,signed='2026-07-11',stage='edital_published',refs=[first])
        second = publish_act(self.connection,opening)
        self.assertEqual((second['contest_id'],second['revision']), (recorded['contest_id'],2))
        rows = self.connection.execute('''SELECT envelope FROM public.dentro_iaia_official_act_outbox
            WHERE contest_id=%s ORDER BY revision''',(second['contest_id'],)).fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][0]['payload']['acts'][0]['facts'],{})
        changed = deepcopy(first)
        changed['source']['document_digest'] = 'a'*64
        self.assertEqual(publish_act(self.connection,changed)['status'],'pending')

    def test_rollback_leaves_no_current_row_or_outbox(self):
        first = evidence(uuid4().hex)
        with self.connection.transaction(force_rollback=True):
            contest = publish_act(self.connection,first)['contest_id']
        for table in ('dentro_iaia_official_act_snapshot','dentro_iaia_official_act_outbox'):
            self.assertEqual(self.connection.execute(f'SELECT count(*) FROM public.{table} WHERE contest_id=%s',
                                                      (contest,)).fetchone(),(0,))
