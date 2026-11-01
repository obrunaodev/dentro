import tempfile
import unittest
from pathlib import Path

from runtime.model_store import initialize_model_metadata


class ModelMetadataTest(unittest.TestCase):
    def test_only_metadata_is_copied_and_runtime_changes_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination = Path(directory) / 'source', Path(directory) / 'private'
            source.mkdir(); (source / 'model').write_text('legacy metadata')
            initialize_model_metadata(str(source), str(destination))
            copied = destination / 'manifests/model'
            self.assertEqual(copied.read_text(), 'legacy metadata')
            copied.write_text('migrated metadata')
            initialize_model_metadata(str(source), str(destination))
            self.assertEqual(copied.read_text(), 'migrated metadata')
            self.assertEqual((source / 'model').read_text(), 'legacy metadata')
            self.assertFalse((destination / 'blobs').exists())

    def test_existing_new_metadata_does_not_reimport_old_manifests(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination = Path(directory) / 'source', Path(directory) / 'private'
            source.mkdir(); (destination / 'manifests-v2').mkdir(parents=True)
            initialize_model_metadata(str(source), str(destination))
            self.assertFalse((destination / 'manifests').exists())
