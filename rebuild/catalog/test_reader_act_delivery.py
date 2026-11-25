"""Exercise compatibility with signed municipal openings admitted under older issuer keys."""

import os
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.reader_act_delivery import publish
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_municipal_opening import qualify
from rebuild.listings.test_reader_act_evidence import DAY, SCOPE, SOURCE, TEXT


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class LegacyReaderDeliveryTests(TestCase):
    def setUp(self):
        self.connection = psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True)
        self.addCleanup(self.connection.close)
        self.enterContext(self.connection.transaction(force_rollback=True))
        self.label = 'Município de Exemplo'
        self.source = dict(SOURCE, document_digest=digest(uuid4().bytes))
        self.act = qualify(SCOPE, self.label, TEXT, DAY, self.source)
        self.legacy = self.old('Prefeitura Municipal de Exemplo')

    def old(self, name):
        territory = {k:v for k,v in self.act['beneficiary'].items() if k not in ('institution_id','name')}
        issuer = 'institution:' + digest(canonical([territory, normalized(name)]))
        return dict(self.act, identity=dict(self.act['identity'],issuer_id=issuer),
                    beneficiary=dict(self.act['beneficiary'],institution_id=issuer,name=name))

    def test_exact_legacy_act_and_its_new_followup_keep_original_id(self):
        opening = publish_act(self.connection, self.legacy)
        observed = publish(self.connection, self.act)
        self.assertEqual((observed['status'],observed['contest_id']), ('replayed',opening['contest_id']))
        changed = dict(self.act, identity=dict(self.act['identity'],kind='retificacao',identifier='new-locator'),
                       references=[self.act['identity']],lifecycle=None,facts={})
        followup = publish(self.connection, changed)
        self.assertEqual((followup['status'],followup['contest_id'],followup['revision']), ('queued',opening['contest_id'],2))
        self.assertEqual(publish(self.connection, changed)['sequence'], followup['sequence'])

    def test_conflicting_original_or_multiple_historical_contests_stay_held(self):
        publish_act(self.connection, self.legacy)
        different = dict(self.act,source=dict(self.source,document_digest=digest(uuid4().bytes)))
        self.assertEqual(publish(self.connection,different)['reason'], 'conflicting_municipal_original')
        publish_act(self.connection,self.old('Prefeitura de Exemplo'))
        self.assertEqual(publish(self.connection,self.act)['reason'], 'conflicting_municipal_issuer_bindings')
