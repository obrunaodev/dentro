"""Require a real source-review/qualification/acquisition replay, not readiness setup SQL."""
import os
import json
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from official_source_qualification import OfficialQualificationReplay
import test_ingestion_contracts as contracts


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL') and os.environ.get('DENTRO_V10B_EVIDENCE_DIR')
                     and os.environ.get('DENTRO_B5_LEGACY_CACHE'),'Private official qualification inputs not supplied')
class OfficialQualificationTest(unittest.TestCase):
    def test_original_source_uses_normal_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            repo=contracts.IngestionPostgresTest.repository(self,Path(directory)/'unused')
            with patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory+'/archive','DENTRO_DATA_DIR':directory,
                'DENTRO_DOWNLOAD_RESERVE_BYTES':'0','DENTRO_PAGE_VALIDATION_MODE':'current'}):
                replay=OfficialQualificationReplay(repo,directory,os.environ['DENTRO_V10B_EVIDENCE_DIR'],os.environ['DENTRO_B5_LEGACY_CACHE'])
                try:
                    result=replay.run()
                except Exception as error:
                    replay.receipt.update(status='failed',failure={'type':type(error).__name__,'message':str(error)})
                    if os.environ.get('DENTRO_B5_RECEIPT'):
                        destination=Path(os.environ['DENTRO_B5_RECEIPT'])
                        destination.write_text(json.dumps(replay.receipt,ensure_ascii=False,indent=2))
                        shutil.copytree(directory,destination.parent/'workflow-snapshot',dirs_exist_ok=True)
                    raise
            self.assertEqual(result['status'],'qualified_sample')
            self.assertFalse(result['coverage_complete'])
            self.assertFalse(result['source_cutover_allowed'])

    def test_changed_capture_is_rejected_before_qualification(self):
        with tempfile.TemporaryDirectory() as directory:
            captures=Path(directory)/'captures'
            shutil.copytree(os.environ['DENTRO_V10B_EVIDENCE_DIR'],captures)
            root=captures/'root.html'
            root.write_bytes(root.read_bytes()+b'changed capture')
            replay=OfficialQualificationReplay(None,directory,captures,os.environ['DENTRO_B5_LEGACY_CACHE'])
            with self.assertRaises(AssertionError):replay.verify_captures()
