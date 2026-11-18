"""Exercise durable status-only jobs and source-scoped reopening evidence on PostgreSQL."""
from datetime import date
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.test_act_snapshots import evidence
from rebuild.listings import active_anchor_store, range_store


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class ActiveAnchorStoreTests(unittest.TestCase):
    def test_status_only_checkpoint_replays_and_uses_only_its_prior_source(self):
        root, run, day = uuid4().hex, uuid4().hex * 2, date(2040,1,2)
        payload = {'official_act_availability': [{},{}]}
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'],autocommit=True) as connection:
            for _ in range(2):
                range_store.commit(connection,run,root,day,1,'c'*64,payload)
            offsets = connection.execute('SELECT ordinal FROM public.dentro_iaia_official_act_intake '
                                         'WHERE run_id=%s ORDER BY ordinal',(run,)).fetchall()
            self.assertEqual(offsets,[(0,),(1,)])
            act = evidence(uuid4().hex)
            publish_act(connection,act)
            anchor = {'identity': act['identity'],'source_identity':act['source'],'detail_url':act['source']['url']}
            connection.execute('''INSERT INTO public.dentro_iaia_active_source_anchor
                (root_id,act_key,anchor,run_id,publication_day,attempt,ordinal)
                VALUES (%s,%s,%s,%s,%s,1,0)''',(root,act_key(act['identity']),Jsonb(anchor),run,day))
            self.assertEqual(active_anchor_store.observed_batch(connection,root,day),([anchor],0))
            active_anchor_store.require_prior(connection,root,{'active_index_prior_anchors':[anchor]},anchor)
            for other, recorded in ((uuid4().hex,[anchor]),(root,[]),(root,[{**anchor,'detail_url':'elsewhere'}])):
                with self.assertRaisesRegex(ValueError,'previously verified source'):
                    active_anchor_store.require_prior(connection,other,{'active_index_prior_anchors':recorded},anchor)
