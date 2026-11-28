"""Replay an official handoff opening on its disposable iaia PostgreSQL copy."""

from base64 import b64encode
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
from unittest import TestCase, skipUnless
from urllib.parse import urlsplit

from rebuild.extraction.queue import StaleWork
from rebuild.core.encoding import digest
from rebuild.institutions.sync import connect
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_scope import register_scope, withdraw_scope
from rebuild.catalog.contest_identity_store import assign_contest_identity, read_contest_identity
from rebuild.catalog.handoff_canonical_issuer import record
from rebuild.catalog.handoff_issuer_policy import IssuerPolicy
from rebuild.catalog.opening_act_store import assign_opening_act, read_opening_act
from rebuild.catalog.organizer_referral import read_organizer_referral
from rebuild.catalog.reviewed_allocation_store import read as read_allocation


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

    def test_official_edital_referrals_reproduce_with_exact_current_scope(self):
        opening,_ = self._assign_pair()
        source = opening['observation']['source']
        run,origin = source['run_id'],source['origin_id']
        window = read_native_window(self.pg,run,origin,first_page=1,limit=2)
        fields = ('page','candidate_id','decision_id','decision_digest')
        fragments = [{**{key:page[key] for key in fields},'part':0,'start':start,'stop':stop}
                     for page,(start,stop) in zip(window['pages'],((137,168),(91,110)),strict=True)]
        reference = {'version':1,'receipt_binding':source['receipt_binding'],'fragments':fragments}
        scope = register_scope(self.pg,run,origin,reference,'isolated-e2-test','Read complete printed delegation clauses')
        clause_proof = scope['proof_id']
        referral = read_organizer_referral(self.pg,self.proof,self.binding,clause_proof)
        self.assertEqual((referral['status'],referral['contest_id']),('reviewed_referral',opening['contest_id']))
        self.assertEqual(referral['assertions']['execution']['banca_as_printed'],'Fundep')
        self.assertEqual(referral['assertions']['original_edital_referral']['discovery_roots'],
                         ['https://www.emater.mg.gov.br/','https://www.gestaodeconcursos.com.br/'])
        self.assertFalse(referral['event_authority'] or referral['attachment_authority'])
        self.assertEqual(read_organizer_referral(self.pg,self.proof,self.binding,clause_proof),referral)
        withdraw_scope(self.pg,clause_proof,'isolated-e2-test','Withdraw only this disposable referral proof')
        with self.assertRaisesRegex(StaleWork,'withdrawn'):
            read_organizer_referral(self.pg,self.proof,self.binding,clause_proof)

    def test_directory_refresh_reuses_contest_and_preserves_first_binding(self):
        from rebuild.institutions.directory_capture import envelope
        from rebuild.institutions.directory_store import reconcile

        opening,act = self._assign_pair()
        qualification,revision,review = self.pg.execute('''SELECT qualification_id,directory_revision,policy
            FROM public.dentro_iaia_handoff_canonical_issuer WHERE binding_id=%s''',(self.binding,)).fetchone()
        policy,metadata,raw = self.pg.execute('''SELECT r.policy,c.metadata,d.raw_body
            FROM public.dentro_iaia_directory_revision r JOIN public.dentro_iaia_directory_check c USING (revision)
            JOIN public.dentro_iaia_institution_document d ON d.document_digest=c.document_digest
            WHERE revision=%s ORDER BY c.retrieved_at DESC LIMIT 1''',(revision,)).fetchone()
        candidates = self.pg.execute('''SELECT native_id FROM public.dentro_iaia_directory_member
            WHERE revision=%s AND native_id<>%s ORDER BY native_id''',(revision,review['profile_url'])).fetchall()
        paths = [urlsplit(url).path.encode() for url, in candidates]
        pattern = rb'(<a href="(?:'+b'|'.join(map(re.escape,paths))+rb')"[^>]*>[^<]+)(</a>)'
        changed, count = re.subn(pattern,rb'\1 (fixture)\2',raw,count=1)
        self.assertEqual(count,1)

        def check(body):
            now = datetime.now(timezone.utc)
            doc = {**metadata,'sha256':digest(body),'retrieved_at':now.isoformat(),'raw_base64':b64encode(body).decode()}
            return reconcile(self.pg,{**envelope(policy,now),'outcome':'fetched',
                                     'retrieved_at':now.isoformat(),'document':doc},policy)

        self.addCleanup(check,raw)
        self.assertNotEqual(check(changed)['revision'],revision)
        with self.assertRaisesRegex(StaleWork,'Prior issuer binding'):
            read_contest_identity(self.pg,self.proof,issuer_binding_id=self.binding)
        refreshed = record(self.pg,qualification,IssuerPolicy(**review))['binding_id']
        self.assertNotEqual(refreshed,self.binding)
        current = read_contest_identity(self.pg,self.proof,issuer_binding_id=refreshed)
        self.assertEqual((current['contest_id'],current['observation']['issuer_binding_id']),
                         (opening['contest_id'],refreshed))
        self.assertEqual(read_opening_act(self.pg,current['contest_id'],self.proof,
                                        issuer_binding_id=refreshed)['act_id'],act['act_id'])
        self.assertEqual(self.pg.execute('''SELECT observation->>'issuer_binding_id'
            FROM public.dentro_iaia_contest_opening WHERE review_proof_id=%s''',(self.proof,)).fetchone(),(self.binding,))

    def test_z_withdrawn_native_proof_cannot_replay_stored_identities(self):
        opening,_ = self._assign_pair()
        withdraw_scope(self.pg,self.proof,'isolated-e1-test','Withdraw only this disposable opening proof')
        with self.assertRaisesRegex(StaleWork,'withdrawn'):
            read_contest_identity(self.pg,self.proof,issuer_binding_id=self.binding)
        with self.assertRaisesRegex(StaleWork,'withdrawn'):
            assign_opening_act(self.pg,opening['contest_id'],self.proof,issuer_binding_id=self.binding)
