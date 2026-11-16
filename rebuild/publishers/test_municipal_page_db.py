"""PostgreSQL regressions for retained C2.2 exact-page proofs."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'rebuild/institutions'))
sys.path.insert(0, str(ROOT / 'rebuild/publishers'))
from sync import connect
from publisher import (load_municipal_page_proofs,
                       municipal_page_proof_report, qualify_municipal_page_proofs,
                       qualification_report)


class MunicipalPageDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy, cls.proofs = load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json')
        cls.connection = connect()

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def test_idempotent_import_and_late_failure_rollback(self):
        connection = self.connection
        before = connection.execute('SELECT count(*) FROM public.dentro_iaia_municipal_page_proof').fetchone()[0]
        first = qualify_municipal_page_proofs(connection, self.policy, self.proofs)
        second = qualify_municipal_page_proofs(connection, self.policy, self.proofs)
        after = connection.execute('SELECT count(*) FROM public.dentro_iaia_municipal_page_proof').fetchone()[0]
        self.assertEqual(first, second)
        self.assertEqual(after, before)
        invalid = [dict(proof) for proof in self.proofs]
        invalid[1]['page_text'] = 'x' * 20_001
        with self.assertRaises(psycopg.errors.CheckViolation):
            qualify_municipal_page_proofs(connection, self.policy, invalid)
        self.assertEqual(connection.execute('SELECT count(*) FROM public.dentro_iaia_municipal_page_proof').fetchone()[0], before)

    def test_policy_and_source_revocation_withhold_proofs_and_c21_stays_separate(self):
        changed = deepcopy(self.policy)
        changed['reader_status']['state'] = 'review_required'
        report = municipal_page_proof_report(self.connection, changed)
        self.assertEqual(report['state'], 'withheld')
        self.assertTrue(all(row['proof_state'] == 'historical_withheld' for row in report['proofs']))
        act = self.policy['publisher']['observed_institutions'][0]
        try:
            with self.connection.transaction():
                self.connection.execute('''UPDATE public.dentro_iaia_municipal_act_reader SET source_digest=%s
                    WHERE institution_id=%s AND act_identifier=%s AND publication_date=%s''',
                    (self.proofs[0]['receipt']['page_digest'], act['institution_id'], act['act_identifier'], act['publication_date']))
                revoked = municipal_page_proof_report(self.connection, self.policy)
                self.assertEqual(revoked['state'], 'withheld')
                raise RuntimeError('rollback source revocation probe')
        except RuntimeError as error:
            if str(error) != 'rollback source revocation probe':
                raise

    def test_c21_qualifier_remains_directory_anchored(self):
        policy_path = ROOT / 'rebuild/publishers/tribunal_policy.json'
        import json
        policy = json.loads(policy_path.read_text())
        report = qualification_report(self.connection, policy)
        self.assertIn(report['state'], ('qualified', 'pending_recheck'))
        self.assertTrue(all(row['qualification_kind'] == 'exact_issue' for row in report['qualifications']))


if __name__ == '__main__':
    unittest.main()
