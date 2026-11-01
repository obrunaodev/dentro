import unittest
from collectors.authority import merge_authorities, compact_authority_evidence


class AuthorityStorageTest(unittest.TestCase):
    def test_resuming_repeated_evidence_does_not_grow_the_graph(self):
        proof = {'url': 'https://organizer.example/', 'role': 'organizer',
                 'discovered_from': 'https://institution.example/', 'evidence': 'Official organizer'}
        current = [proof]
        for _ in range(20):
            current = merge_authorities(current, current)
        self.assertEqual(current, [proof])

    def test_nested_compaction_preserves_distinct_provenance_and_original_input(self):
        first = {'url': 'https://organizer.example/', 'evidence': 'First official declaration'}
        second = {**first, 'evidence': 'Independent second declaration'}
        original = {'documents': [{'pages': [{'page': 1, 'text': 'Salary 5000'}],
                                   'source_authorities': [first, first, second]}],
                    'discovery_cursor': {'source_authorities': [first, first]}}
        compact = compact_authority_evidence(original)
        self.assertEqual(compact['documents'][0]['source_authorities'], [first, second])
        self.assertEqual(compact['discovery_cursor']['source_authorities'], [first])
        self.assertEqual(compact['documents'][0]['pages'], original['documents'][0]['pages'])
        self.assertEqual(len(original['documents'][0]['source_authorities']), 3)

    def test_invalid_evidence_lists_fail_at_the_boundary(self):
        for group in ({}, ['invalid'], None):
            with self.assertRaises(ValueError):
                merge_authorities(group)

    def test_oversized_indexed_json_is_rejected_before_database_io(self):
        from app.publication_storage import encode_source_record, MAX_RECORD_BYTES
        self.assertIn('source', encode_source_record({'source': 'fixture'}))
        with self.assertRaisesRegex(ValueError, '32 MiB'):
            encode_source_record({'evidence': 'x' * MAX_RECORD_BYTES})
