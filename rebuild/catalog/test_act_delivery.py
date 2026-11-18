"""Verify transactional public revisions, replay and isolation of rejected acquisitions."""
from copy import deepcopy
import os
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.availability_delivery import publish_availability
from rebuild.catalog.delivery_outbox import _entry
from rebuild.catalog.test_availability_wire import availability_observation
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

    def test_availability_requires_published_exact_opening_and_replays_same_lane_event(self):
        gazette = 'https://dom-web.pbh.gov.br/visualizacao/ato/135791'
        opening = evidence(uuid4().hex, stage='edital_published', facts={'official_gazette_url': gazette})
        opening['identity']['kind'] = 'edital'
        observed = availability_observation(opening)
        self.assertEqual(publish_availability(self.connection, observed)['status'], 'pending')
        accepted = publish_act(self.connection, opening)
        wrong = deepcopy(observed)
        wrong['source_identity']['official_gazette_url'] = None
        self.assertEqual(publish_availability(self.connection, wrong)['status'], 'pending')
        wrong['source_identity'].update(official_gazette_url=gazette, document_digest='3' * 64)
        self.assertEqual(publish_availability(self.connection, wrong)['status'], 'pending')
        first = publish_availability(self.connection, observed)
        replay = publish_availability(self.connection, observed)
        contest = accepted['contest_id']
        self.assertEqual(first, {'status': 'queued', 'contest_id': contest, 'sequence': accepted['sequence'] + 1})
        self.assertEqual(replay, {**first, 'status': 'replayed'})
        entry = _entry(self.connection, first['sequence'])
        self.assertEqual(entry.message['payload'], {'contest_id': contest, 'observation': observed})
        recapture = deepcopy(observed)
        recapture.update(proof_id='d'*64)
        recapture['observation_source']['document_digest'] = 'f'*64
        self.assertEqual(publish_availability(self.connection,recapture),replay)
        newer = availability_observation(opening,day='2026-11-07')
        self.assertEqual(publish_availability(self.connection,newer)['sequence'],first['sequence']+1)
