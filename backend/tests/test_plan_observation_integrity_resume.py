"""Verify incomplete integrity checks produce bounded, non-destructive retry plans."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import plan_observation_integrity_resume as plan


class IntegrityResumePlanTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(plan,'ROOT',self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        manifest = b'{"type":"complete"}\n'
        (self.root/'clone-manifest.jsonl').write_bytes(manifest)
        self.manifest_sha = hashlib.sha256(manifest).hexdigest()
        self.previous = {'complete':False,'system_identifier':'7703332848834527266',
            'manifest_sha256':self.manifest_sha,'catalog':{'tables':[]},'non_btree_indexes':[],
            'orphan_toast':[],'batches':{
                '0':{'index':0,'status':'passed','kind':'index','entries':[{'pattern':'public.passed'}]},
                '1':{'index':1,'status':'failed','kind':'table','entries':[{'pattern':'public.retry','logged_name':'name','toast_logged_name':None}]}}}
        (self.root/'amcheck.json').write_text(json.dumps(self.previous))
        (self.root/'candidate-stop.json').write_text(json.dumps({'exit':0,
            'system_identifier':'7703332848834527266','container':'dentro-st16-db-20261115','control_sha256':'a'*64}))

    def test_only_unpassed_objects_are_planned_without_execution(self):
        plan.main()
        result = json.loads((self.root/'amcheck-resume-plan.json').read_text())
        self.assertEqual(result['passed_batches_retained'],[0])
        self.assertEqual(len(result['pending_objects']),1)
        self.assertEqual(result['pending_objects'][0]['entry']['pattern'],'public.retry')
        self.assertEqual(result['pending_objects'][0]['argv'][-2:],['-t','public.retry'])
        with self.assertRaisesRegex(ValueError,'must be preserved'):
            plan.main()

    def test_wrong_manifest_is_rejected(self):
        self.previous['manifest_sha256'] = 'wrong'
        (self.root/'amcheck.json').write_text(json.dumps(self.previous))
        with self.assertRaisesRegex(ValueError,'identity-bound'):
            plan.main()
        self.assertFalse((self.root/'amcheck-resume-plan.json').exists())


if __name__ == '__main__':
    unittest.main()
