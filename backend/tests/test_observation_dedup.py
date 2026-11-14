"""Deduplicate listing metadata without discarding document evidence or progress transitions."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from postgres_fixtures import PostgreSQLFixture


class ObservationDedupTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo=PostgreSQLFixture(Path(folder.name)/'observations')
        self.observation={'url':'https://publisher.example.org/notice','title':'Public notice'}

    def record(self, observation, source='publisher'):
        return self.repo.record_source_run(source,{'status':'partial','checked_at':'2026-11-01T00:00:00Z',
            'observations':[observation]})

    def test_empty_documents_and_stored_fingerprint_coalesce_in_both_modes(self):
        first=self.record(self.observation)
        fingerprint=self.repo.source_observations(first)[0]['discovery_fingerprint']
        for mode in ('0','1'):
            for additions in ({},{'documents':[]},{'documents':[],'discovery_fingerprint':fingerprint}):
                with self.subTest(mode=mode,additions=additions),patch.dict(os.environ,{'DENTRO_PROGRESSIVE_EXTRACTION':mode}):
                    repeated=self.record({**self.observation,**additions})
                    self.assertEqual(self.repo.source_observations(repeated),[])
                    self.assertEqual(self.repo.source_run(repeated)['deduplicated_observations_count'],1)
        self.assertEqual(len(self.repo.source_runs()),7)
        self.assertEqual(len(self.repo.source_observations()),1)

    def test_nonempty_document_inventory_preserves_changed_and_repeated_evidence(self):
        for mode in ('0','1'):
            with self.subTest(mode=mode),patch.dict(os.environ,{'DENTRO_PROGRESSIVE_EXTRACTION':mode}):
                for accepted in (True,False,False):
                    document={'url':'https://publisher.example.org/file.pdf','sha256':'a'*64,
                        'pages':[{'page':1,'text':'Retained original text','validation':{'accepted':accepted}}]}
                    run=self.record({**self.observation,'documents':[document]})
                    stored,=self.repo.source_observations(run)
                    self.assertIs(stored['documents'][0]['pages'][0]['validation']['accepted'],accepted)
                    self.assertEqual(self.repo.source_run(run)['deduplicated_observations_count'],0)

    def test_cleared_cursor_and_error_fields_are_retained(self):
        for additions in ({'discovery_cursor':{'pending':['https://publisher.example.org/next']}},
                          {'discovery_cursor':None},{'document_errors':[]},
                          {'linked_document_batch':{'next_offset':0}}):
            with self.subTest(additions=additions):
                for _ in range(2):
                    run=self.record({**self.observation,**additions})
                    self.assertEqual(len(self.repo.source_observations(run)),1)

    def test_sources_and_changed_metadata_keep_independent_origins(self):
        first=self.record(self.observation)
        other=self.record(self.observation,source='independent-publisher')
        changed=self.record({**self.observation,'title':'Corrected public notice'})
        self.assertTrue(all(len(self.repo.source_observations(run))==1 for run in (first,other,changed)))
