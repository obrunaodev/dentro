"""Replay an official handoff opening on its disposable iaia PostgreSQL copy."""

from datetime import date
import json
import os
from pathlib import Path
import re
from unittest import TestCase, skipUnless

from rebuild.extraction.queue import StaleWork
from rebuild.listings.runner import connect
from .act_scope import withdraw_scope
from .contest_identity_store import assign_contest_identity, read_contest_identity
from .opening_act_store import assign_opening_act, read_opening_act
from .reviewed_allocation_store import read as read_allocation


_CASE = Path(__file__).resolve().parents[2]/'docs/verification/dentro-rebuild/evidence/emater-opening-page1-verified.json'
_HOST = re.compile(r'dentro-rebuild-b11-stateopeninge1[a-z0-9-]+-iaia-db-1')


@skipUnless(os.environ.get('DENTRO_STATE_OPENING_DISPOSABLE'), 'requires the disposable opening runtime candidate')
class HandoffOpeningRuntimeTests(TestCase):
    def setUp(self):
        host = os.environ['DENTRO_STATE_OPENING_DISPOSABLE']
        selector = f'host={host} port=5432 dbname=dentro_iaia user=dentro_iaia_app'
        if (not _HOST.fullmatch(host) or os.environ.get('DATABASE_DSN')!=selector
                or any(key.startswith('PG') for key in os.environ)):
            self.skipTest('only the exact isolated PostgreSQL candidate may receive fixture writes')
        self.pg = connect()
        self.addCleanup(self.pg.close)
        self.assertEqual(self.pg.info.host,host)
        self.case = json.loads(_CASE.read_text())['opening']
        self.proof = self.case['proof_id']
        self.binding = os.environ['DENTRO_STATE_OPENING_BINDING']

    def _assign_pair(self):
        opening = assign_contest_identity(self.pg,self.proof,issuer_binding_id=self.binding)
        self.assertEqual(opening['status'],'assigned')
        act = assign_opening_act(self.pg,opening['contest_id'],self.proof,issuer_binding_id=self.binding)
        self.assertEqual(act['status'],'assigned')
        return opening,act

    def test_original_binds_distinct_contest_and_opening_act_without_catalog_approval(self):
        opening,act = self._assign_pair()
        observation = opening['observation']
        self.assertFalse(opening['fact_approval'] or act['fact_approval'])
        self.assertNotEqual(opening['contest_id'],act['act_id'])
        self.assertEqual(observation['issuer_binding_id'],self.binding)
        self.assertEqual(observation['source'],self.case['source'])
        self.assertEqual(date.fromisoformat(observation['publication']['publication_date']),date(2026,7,29))
        self.assertEqual(observation['subject']['regime_as_printed'],'CLT')
        self.assertEqual(act['observation']['identity']['contest_id'],opening['contest_id'])
        replay_opening,replay_act = self._assign_pair()
        self.assertEqual((replay_opening['contest_id'],replay_act['act_id']),(opening['contest_id'],act['act_id']))
        allocation = read_allocation(self.pg,self.case['allocation_id'])
        self.assertFalse(allocation['fact_approval'])
        self.assertEqual(self.pg.execute('''SELECT count(*) FROM public.dentro_iaia_official_outbox
                  WHERE contest_id=%s''',(opening['contest_id'],)).fetchone(),(0,))

    def test_idle_non_autocommit_replays_exact_pair(self):
        opening,act = self._assign_pair()
        self.pg.autocommit = False
        self.assertEqual(read_contest_identity(self.pg,self.proof,issuer_binding_id=self.binding)['contest_id'],
                         opening['contest_id'])
        self.assertEqual(read_opening_act(self.pg,opening['contest_id'],self.proof,
                                         issuer_binding_id=self.binding)['act_id'],act['act_id'])

    def test_missing_explicit_binding_and_different_contest_cannot_link(self):
        self.assertEqual(read_contest_identity(self.pg,self.proof)['reason'],'unsupported_source_authority')
        opening,_ = self._assign_pair()
        self.assertEqual(read_opening_act(self.pg,'11111111-1111-4111-8111-111111111111',self.proof,
                          issuer_binding_id=self.binding)['reason'],'contest_mismatch')
        self.assertNotEqual(opening['contest_id'],'11111111-1111-4111-8111-111111111111')

    def test_z_withdrawn_native_proof_cannot_replay_stored_identities(self):
        opening,_ = self._assign_pair()
        withdraw_scope(self.pg,self.proof,'isolated-e1-test','Withdraw only this disposable opening proof')
        with self.assertRaisesRegex(StaleWork,'withdrawn'):
            read_contest_identity(self.pg,self.proof,issuer_binding_id=self.binding)
        with self.assertRaisesRegex(StaleWork,'withdrawn'):
            assign_opening_act(self.pg,opening['contest_id'],self.proof,issuer_binding_id=self.binding)
