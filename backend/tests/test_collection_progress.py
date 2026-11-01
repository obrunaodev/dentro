import unittest

from collectors.progress import collection_complete


class CollectionProgressTest(unittest.TestCase):
    def test_completed_legacy_partial_is_not_unfinished(self):
        self.assertTrue(collection_complete({'status': 'partial', 'sweep_complete': True, 'observations': []}))

    def test_remaining_work_never_counts_as_complete(self):
        pending = [
            {'sweep_complete': False}, {'status': 'failed'}, {'listing_status': 'failed'},
            {'document_batch': {'next_offset': 3}}, {'search_batch': {'next_cursor': {'page': 2}}},
            {'retained_pending_batch': {'remaining': 1}},
            {'outstanding_documents': 1},
            *({'observations': [{key: ['pending']}]} for key in ('document_errors', 'document_deferred', 'discovery_cursor')),
        ]
        for changes in pending:
            with self.subTest(changes=changes):
                self.assertFalse(collection_complete({'status': 'partial', 'sweep_complete': True, **changes}))
