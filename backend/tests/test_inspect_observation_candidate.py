"""Verify candidate preservation comparison with synthetic inspection receipts."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {'ST16_DATABASE_URL':'host=/socket dbname=dentro',
                             'ST16_INSPECT_DEADLINE':str(time.time()+300)}):
    from tools import inspect_observation_candidate as inspect


class CandidateComparisonTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(inspect, 'ROOT', self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.before = {'complete':True,'scope':'full_candidate_baseline','system_identifier':'id','manifest_sha256':'manifest','observation_origins':{'sha256':'a'},
            'witness_69659':[1,2,3,'b'],'table_counts':{'old':3},'references':{'old':{'rows':3}},
            'private_state':{'users.id':{'rows':1}},'sequences':{'public.seq':[4,True]},
            'schema_versions':[[56,'old']]}
        self.after = json.loads(json.dumps(self.before))
        self.after['table_counts']['new'] = 0
        self.after['schema_versions'].append([57,'new'])

    def write(self):
        (self.root/'inspection-before.json').write_text(json.dumps(self.before))
        (self.root/'inspection-after.json').write_text(json.dumps(self.after))

    def test_additive_tables_and_versions_are_allowed(self):
        self.write()
        inspect.compare()
        result = json.loads((self.root/'inspection-comparison.json').read_text())
        self.assertTrue(result['matched'])
        self.assertEqual(result['differences'], [])

    def test_changed_reference_and_sequence_block(self):
        self.after['references']['old']['rows'] = 4
        self.after['sequences']['public.seq'] = [5, True]
        self.write()
        with self.assertRaisesRegex(ValueError, 'state changed'):
            inspect.compare()
        result = json.loads((self.root/'inspection-comparison.json').read_text())
        self.assertEqual(result['differences'], ['references.old','sequences.public.seq'])

    def test_incomplete_receipt_cannot_pass(self):
        self.after['complete'] = False
        self.write()
        with self.assertRaisesRegex(ValueError, 'must be complete'):
            inspect.compare()


if __name__ == '__main__':
    unittest.main()
