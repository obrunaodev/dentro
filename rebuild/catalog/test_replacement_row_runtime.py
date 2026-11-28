"""Check the real paired replacement on an explicitly disposable PostgreSQL candidate."""

from copy import deepcopy
import json
import os
from pathlib import Path
import re
from unittest import TestCase, skipUnless

from rebuild.extraction.queue import StaleWork
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.catalog.act_evidence import _native_window_locked
from rebuild.catalog.handoff_amendment_source import _require_no_competing_listing
from rebuild.catalog.replacement_row_store import record_replacement_row, with_replacement_row


@skipUnless(os.environ.get('DENTRO_REPLACEMENT_REVIEW'), 'requires the paired official disposable PG candidate')
class ReplacementRuntimeTests(TestCase):
    def setUp(self):
        self.pg = connect()
        self.addCleanup(self.pg.close)
        allowed = os.environ.get('DENTRO_REPLACEMENT_DISPOSABLE_DB')
        if (not allowed or not re.fullmatch(r'dentro-rebuild-b11-fundep[a-z0-9-]+-iaia-db-1',allowed)
                or self.pg.info.host!=allowed or any(key.startswith('PG') for key in os.environ)):
            self.skipTest('fixture writes require the exact isolated candidate')
        self.review = json.loads(Path(os.environ['DENTRO_REPLACEMENT_REVIEW']).read_bytes())

    def _record(self, nomination):
        return record_replacement_row(self.pg,nomination,'isolated-official-review',
                                      'Exercise the exact paired official original and replacement')

    def test_record_replay_and_receipt_bound_current_read(self):
        result = self._record(self.review)
        self.assertEqual(self._record(self.review),result)
        checked = with_replacement_row(self.pg,result['proof_id'],lambda db,answer: (db is self.pg,answer))
        self.assertEqual(checked,(True,result))
        self.assertEqual(len({result[key] for key in ('contest_id','opening_act_id','amendment_act_id','offering_id')}),4)
        self.assertEqual(result['amendment']['sei_document'],'148694007')
        self.assertEqual(result['offering']['code'],501)
        self.assertEqual(result['offering']['replacement']['vacancies'],{'total':3,'open':2,'pcd':0,'ppp':1})
        self.assertEqual(result['offering']['replacement'],result['offering']['previous'])
        self.assertFalse(result['selection_eligible'])
        for name in ('employer','organizer'):
            pages = result['citations'][name]['pages']
            self.assertEqual((pages['previous_row'],pages['replacement_marker'],pages['replacement_row']),(2,5,6))

    def test_wrong_sei_sibling_and_superseded_row_withhold_recording(self):
        variants = [deepcopy(self.review) for _ in range(3)]
        seal = variants[0]['employer']['parts']['seal']
        seal['text'] = seal['text'].replace('148694007','147525961')
        variants[1]['organizer']['parts']['replacement_row'] = self.review['organizer']['parts']['previous_row']
        variants[2]['employer']['parts']['seal']['render_sha256'] = 'f' * 64
        for index,nomination in enumerate(variants):
            with self.subTest(nomination=index),self.assertRaises(ValueError):
                self._record(nomination)

    def test_required_native_source_compares_current_policy_at_read(self):
        result = self._record(self.review)
        # The surrounding transaction rolls back the synthetic extra revision.
        # The native dependency check on the same connection sees the change immediately.
        with self.pg.transaction(force_rollback=True):
            revision, = self.pg.execute('SELECT max(revision) FROM dentro_iaia_native_policy').fetchone()
            self.pg.execute('''INSERT INTO dentro_iaia_native_policy (revision,rule_version,reason)
                VALUES (%s,1,'rollback-only freshness regression')''',(revision+1,))
            source = self.review['organizer']
            with self.assertRaisesRegex(StaleWork,'superseded policy'):
                _native_window_locked(self.pg,source['run_id'],source['origin_id'],1,1)
        self.assertEqual(with_replacement_row(self.pg,result['proof_id'],lambda _db,answer:answer),result)

    def test_z_current_read_refuses_revoked_route_on_the_withdrawal_clone(self):
        if (not self.pg.info.host.startswith('dentro-rebuild-b11-fundepfresh')
                or os.environ.get('DENTRO_REPLACEMENT_WITHDRAWAL_TEST')!='1'):
            self.skipTest('requires the separately disposable withdrawal clone')
        approved = self._record(self.review)
        source,listing,generation = self.pg.execute('''SELECT source_key,listing_key,route_generation
            FROM public.dentro_iaia_native_run WHERE run_id=%s''',(self.review['employer']['run_id'],)).fetchone()
        self.assertEqual(revoke(self.pg,source,listing,generation,'Only the disposable freshness clone is withdrawn'),generation+1)
        with self.assertRaisesRegex(StaleWork,'no longer current'):
            with_replacement_row(self.pg,approved['proof_id'],lambda _db,answer:answer)
        saved, = self.pg.execute('SELECT count(*) FROM dentro_iaia_handoff_replacement_row WHERE proof_id=%s',
                                 (approved['proof_id'],)).fetchone()
        self.assertEqual(saved,1)
class ReplacementListingPolicyTests(TestCase):
    def test_unclassified_or_competing_follow_up_holds_even_on_same_day(self):
        selected = {'kind':'document','date':'2026-07-08','caption':'Primeira retificação','url':'original'}
        notice = {'kind':'document','date':'2026-07-08','caption':'Comunicado – Alteração no cronograma','url':'schedule'}
        _require_no_competing_listing([selected,notice],selected)
        for caption in ('Comunicado geral','Comunicado – Alteração no cronograma e retificação do edital'):
            with self.subTest(caption=caption),self.assertRaisesRegex(StaleWork,'later official publication'):
                _require_no_competing_listing([selected,{**notice,'caption':caption}],selected)
