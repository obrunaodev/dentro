"""Verify exact public attribution for a multi-issuer official original."""

from copy import deepcopy
from datetime import date
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from rebuild.listings.shared_issuer_coverage import ARCHIVE, ROOT, attested_issuers


DAY = date(2026, 11, 24)
EXEC, LEG, OTHER = 'municipal:executive:50:5000001', 'municipal:legislative:50:5000001', 'municipal:executive:52:5200001'
PLACES = {EXEC: ('Santa Rita','MS'), LEG: ('Santa Rita','MS'), OTHER: ('Santa Rita','GO')}
LABEL = 'prefeitura municipal de santa rita'


class SharedIssuerCoverageTests(TestCase):
    def setUp(self):
        self.target = {'root': {'id':'gazette','scope':'municipal'}, 'url':ROOT,
                       'profile': {'protocol':'assomasul-gazette','adapter':'portal'}}
        listing, original = ARCHIVE+'?data=24/11/2026', 'https://original.gov.br/2411.pdf'
        self.proof = {'root':ROOT, 'day':DAY.isoformat(), 'issue':'11', 'listing_url':listing,
                      'original_url':original, 'listing_sha256':'b'*64, 'original_sha256':'c'*64,
                      'issuer_page':13, 'label':LABEL, 'branch':'executive', 'verification':'assomasul_dated_issuer_page'}
        def request(url, parent, code):
            return {'url':url, 'parent':parent, 'sha256':code*64, 'method':'GET', 'status':200}
        self.payload = {'state':'checked', 'root':self.target['root'], 'root_url':ROOT, 'day':DAY.isoformat(),
                        'adapter':'portal', 'gaps':[], 'requests':[request(ROOT,None,'a'),request(listing,ROOT,'b'),
                        request(original,listing,'c')], 'archive_coverage':[{'date':DAY.isoformat(),'sha256':'b'*64}],
                        'original_documents':[{'kind':'official_gazette','date':DAY.isoformat(),'url':original,
                        'number':'11','listing_sha256':'b'*64,'document_sha256':'c'*64,'issuer_pages':{LABEL:13}}]}
        self.inputs = digest(canonical([self.target['root'], ROOT, self.target['profile'], DAY.isoformat()]))

    def witnesses(self, payload=None, proof=None, inputs=None, receipt=None, evidence_sha=None):
        body = self.payload if payload is None else payload
        proof = self.proof if proof is None else proof
        bindings = [(scope, evidence_sha or digest(canonical(proof)), proof) for scope in PLACES]
        return list(attested_issuers(self.target, DAY, inputs or self.inputs, receipt or digest(canonical(body)),
                                     body, bindings, PLACES))

    def test_only_printed_registered_issuer_matches_in_its_own_power_and_state(self):
        self.assertEqual(self.witnesses(), [(EXEC,self.proof['original_url'],'c'*64,13)])
        self.assertFalse(self.witnesses(proof={**self.proof,'issuer_page':14}))
        self.assertFalse(self.witnesses(proof={**self.proof,'original_sha256':'a'*64}))
        self.assertFalse(self.witnesses(inputs='a'*64))
        self.assertFalse(self.witnesses(receipt='a'*64))
        self.assertFalse(self.witnesses(evidence_sha='a'*64))

    def test_new_issue_can_attest_a_known_issuer_only_with_current_pdf_and_page(self):
        prior = {**self.proof,'day':'2026-11-23','issue':'10','issuer_page':7,
                 'original_url':'https://original.gov.br/2311.pdf', 'original_sha256':'d'*64,
                 'listing_url':ARCHIVE+'?data=23/11/2026'}
        self.assertEqual(self.witnesses(proof=prior), self.witnesses())
        for mutation in ('missing_heading','bad_number','missing_pdf','wrong_listing','missing_root','partial'):
            body = deepcopy(self.payload)
            if mutation == 'missing_heading': body['original_documents'][0]['issuer_pages'] = {}
            if mutation == 'bad_number': body['original_documents'][0]['issuer_pages'][LABEL] = True
            if mutation == 'missing_pdf': body['requests'][-1]['status'] = 403
            if mutation == 'wrong_listing': body['requests'][-1]['parent'] = 'https://unrelated.gov.br/'
            if mutation == 'missing_root': del body['requests'][0]
            if mutation == 'partial': body['gaps'] = [{'reason':'missing supplement'}]
            with self.subTest(mutation=mutation):
                self.assertFalse(self.witnesses(payload=body,proof=prior))

    def test_postgres_snapshot_requires_latest_enabled_matching_completed_observation(self):
        import os
        from datetime import datetime, timezone
        from psycopg import connect
        from psycopg.types.json import Jsonb
        from rebuild.listings.shared_issuer_coverage import shared_observations
        from rebuild.listings.source_url_registry import _record

        if 'DENTRO_TEST_DISCOVERY_DSN' not in os.environ:
            self.skipTest('Isolated PostgreSQL required')
        as_of = datetime(2026, 11, 25, 16, tzinfo=timezone.utc)
        key, run, target = 'a'*64, 'b'*64, self.target
        result = {'run_id':run,'root_id':target['root']['id'],'task_count':1,'states':{'checked':1},
                  'failed_retries':0,'retries_pending':0,'checkpoint_file':'stored'}
        with connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as db:
            _record(db,[EXEC,LEG],'diario','gazette',DAY,ROOT,self.proof)
            db.execute("""INSERT INTO dentro_iaia_source_recheck_schedule
                (schedule_key,kind,target,first_day,due_day,available_at)
                VALUES (%s,'range',%s,%s,%s,%s)""",(key,Jsonb(target),as_of.date(),as_of.date(),as_of))
            db.execute("""INSERT INTO dentro_iaia_date_range_checkpoint
                (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload) VALUES
                (%s,%s,%s,1,%s,%s,%s)""",(run,target['root']['id'],DAY,self.inputs,
                digest(canonical(self.payload)),Jsonb(self.payload)))
            db.execute("""INSERT INTO dentro_iaia_source_recheck_observation
                (schedule_key,observation_day,state,result,target) VALUES (%s,%s,'complete',%s,%s)""",
                (key,as_of.date(),Jsonb(result),Jsonb(target)))
            def witnessed():
                return [r[0] for r in shared_observations(db,as_of,PLACES)]
            self.assertEqual(witnessed(), [EXEC])
            db.execute("UPDATE dentro_iaia_source_recheck_schedule SET target=%s WHERE schedule_key=%s",
                       (Jsonb({**target,'lookback':5}),key))
            self.assertEqual(witnessed(), [])
            db.execute("UPDATE dentro_iaia_source_recheck_schedule SET target=%s, enabled=false WHERE schedule_key=%s",
                       (Jsonb(target),key))
            self.assertEqual(witnessed(), [])
            db.execute("UPDATE dentro_iaia_source_recheck_schedule SET enabled=true WHERE schedule_key=%s",(key,))
            db.execute("UPDATE dentro_iaia_source_recheck_observation SET state='incomplete' WHERE schedule_key=%s",(key,))
            self.assertEqual(witnessed(), [])
            db.execute("UPDATE dentro_iaia_source_recheck_schedule SET enabled=false WHERE schedule_key=%s",(key,))
