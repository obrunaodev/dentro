"""Keep candidate schema writes behind complete identity-bound evidence."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {'ST16_DATABASE_URL':'host=/socket dbname=dentro',
                             'ST16_SCHEMA_DEADLINE':str(time.time()+300)}):
    from tools import apply_observation_candidate_schema as apply


class SchemaProofGateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(apply,'ROOT',self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        manifest = b'{"type":"complete"}\n'
        (self.root/'clone-manifest.jsonl').write_bytes(manifest)
        self.sha = hashlib.sha256(manifest).hexdigest()
        self.expected = '7703332848834527266'
        self.records = {
            'clone-inventory.json':{'complete':True,'manifest_sha256':self.sha},
            'checksums-result.json':{'exit':0,'system_identifier':self.expected,'manifest_sha256':self.sha},
            'amcheck.json':{'complete':True,'system_identifier':self.expected,'manifest_sha256':self.sha},
            'inspection-before.json':{'complete':True,'scope':'full_candidate_baseline','system_identifier':self.expected,'manifest_sha256':self.sha,'observation_origins':{'rows':1},'table_counts':{'a':1},'private_state':{'users':1},'references':{'a':1},'reference_tables_selected':['a']},
        }

    def test_incomplete_or_wrong_identity_stops_before_connection(self):
        for file,field,value in (('amcheck.json','complete',False),
                                 ('inspection-before.json','manifest_sha256','wrong'),
                                 ('checksums-result.json','exit',1),
                                 ('inspection-before.json','scope','private_user_owned_rows_only')):
            with self.subTest(file=file):
                original = self.records[file][field]
                self.records[file][field] = value
                for name,record in self.records.items():
                    (self.root/name).write_text(json.dumps(record))
                with self.assertRaisesRegex(ValueError,'proofs are required'):
                    apply.main()
                self.records[file][field] = original


if __name__ == '__main__':
    unittest.main()
