from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.bootstrap_discovery import initialize_discovery
from app.job_queue import JobQueue
from app.source_registry import SourceRegistry
from app.source_review import decide_source, review_page, ReviewConflict
from app.source_validation import validate_candidate
from platform_fixtures import seed_registry


class PublisherReviewTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'review.db'))
        entry = seed_registry(self.repo, self.directory.name)
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        self.registry = SourceRegistry(self.repo)
        self.registry.discover({**entry, 'id': 'candidate', 'url': 'https://publisher.example.org/new', 'definition': None})
        self.actor = {'id': self.repo.create_user('reviewer', 'testing', 'admin'), 'username': 'reviewer'}
        self.decision = {'action': 'approve', 'note': 'Official institution links to the publication channel.',
            'institution': 'Confirmed institution', 'identity_confirmed': True, 'evidence_url': 'https://publisher.example.org/official',
            'jurisdiction': 'state', 'branch': 'executive', 'state': 'AA', 'municipality_id': None}

    def test_authority_can_be_confirmed_without_pretending_extraction_is_ready(self):
        entry = decide_source(self.repo, 'candidate', 1, self.decision, self.actor)
        self.assertEqual(entry['authority_status'], 'approved')
        self.assertIsNone(entry['definition'])
        self.assertEqual(entry['authority_review']['reviewer'], 'reviewer')
        self.assertEqual(review_page(self.repo)['items'], [])
        page = review_page(self.repo, authority='approved')
        self.assertFalse(page['items'][0]['collector_ready'])

    def test_confirmation_requires_evidence_and_the_correct_municipality_state(self):
        for fields in ({'identity_confirmed': False}, {'evidence_url': 'https://127.0.0.1/'},
                       {'jurisdiction': 'municipal', 'municipality_id': '9999999'}, {'state': 'ZZ'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                decide_source(self.repo, 'candidate', 1, {**self.decision, **fields}, self.actor)
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_rejection_excludes_the_source_from_all_runtime_lookups(self):
        entry = decide_source(self.repo, 'candidate', 1, {**self.decision, 'action': 'reject'}, self.actor)
        self.assertEqual(entry['authority_status'], 'rejected')
        self.assertNotIn('candidate', self.registry.due())
        self.assertEqual(self.registry.summary()['sources'], 1)
        page = self.registry.directory({'scopes': ['state'], 'branches': ['executive'], 'states': [{'code': 'AA', 'cities': []}]})
        self.assertNotIn('candidate', [item['id'] for item in page['items']])
        self.assertEqual(review_page(self.repo, authority='rejected')['items'][0]['id'], 'candidate')

    def test_stale_review_cannot_overwrite_an_updated_validation(self):
        current = self.registry.get('candidate')
        self.registry.revise(current, 1, 'validation')
        with self.assertRaises(ReviewConflict):
            decide_source(self.repo, 'candidate', 1, self.decision, self.actor)
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_page_cursor_visits_every_candidate_without_duplicates(self):
        original = self.registry.get('candidate')
        for index in range(4):
            self.registry.discover({**original, 'id': f'candidate-{index}', 'url': f'https://publisher.example.org/{index}'})
        seen, cursor = [], None
        while True:
            page = review_page(self.repo, after=cursor, limit=2)
            seen.extend(item['id'] for item in page['items'])
            cursor = page['next_cursor']
            if cursor is None:
                break
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)

    def test_search_matches_the_displayed_city_name_from_the_locality_directory(self):
        current = self.registry.get('candidate')
        current.update(jurisdiction='municipal', geography={'jurisdiction': 'municipal', 'state': 'AA', 'municipality_id': '1100001'})
        self.registry.revise(current, 1, 'locality-correction')
        page = review_page(self.repo, query='Fixture city')
        self.assertEqual([item['id'] for item in page['items']], ['candidate'])
        self.assertEqual(page['items'][0]['location_name'], 'Fixture city · AA')

    def test_old_validator_results_cannot_activate_a_collector(self):
        current = self.registry.get('candidate')
        current.update(protocol_validation={'status': 'sample_validated'}, proposed_definition=self.registry.get('publisher_fixture')['definition'])
        self.registry.revise(current, 1, 'old-validation')
        entry = decide_source(self.repo, 'candidate', 2, self.decision, self.actor)
        self.assertIsNone(entry['definition'])

    def test_confirmed_publisher_can_receive_a_technical_fix_without_another_authority_review(self):
        decide_source(self.repo, 'candidate', 1, self.decision, self.actor)
        queue = JobQueue(self.repo)
        queue.enqueue('source_validation', 'validate', {'source_id': 'candidate'})
        job = queue.claim(['source_validation'])
        policy = self.registry.dataset('discovery_policy.json')
        policy['request_interval_seconds'] = 0
        with self.repo.connection() as db:
            db.execute('UPDATE reference_datasets SET payload=? WHERE name=?', (json.dumps(policy), 'discovery_policy.json'))
        text = 'Diario Oficial 31/10/2026. ' + 'Atos administrativos publicados. ' * 8
        with patch('app.source_validation.fetch', side_effect=[b'<input type="hidden" value="https://files.example.org/?i=edition.pdf">', b'%PDF-1.4 sample']), \
                patch('app.source_validation.extract_pdf', return_value=('extracted', [{'page': 1, 'text': text}])), \
                patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = validate_candidate(self.repo, 'candidate', job)
        entry = self.registry.get('candidate')
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(entry['authority_status'], 'approved')
        self.assertTrue(entry['definition']['config']['publication_links'])
        self.assertIn('files.example.org', entry['definition']['allowed_hosts'])
        self.assertEqual(entry['authority_review']['reviewer'], 'reviewer')

    def test_manual_link_is_not_accepted_as_a_diary_edition(self):
        queue = JobQueue(self.repo)
        queue.enqueue('source_validation', 'validate', {'source_id': 'candidate'})
        policy = self.registry.dataset('discovery_policy.json')
        policy['request_interval_seconds'] = 0
        with self.repo.connection() as db:
            db.execute('UPDATE reference_datasets SET payload=? WHERE name=?', (json.dumps(policy), 'discovery_policy.json'))
        with patch('app.source_validation.fetch', return_value=b'<a href="/manual.pdf">Guia para pesquisa do Diario Oficial</a>'), \
                patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = validate_candidate(self.repo, 'candidate', queue.claim(['source_validation']))
        self.assertEqual(result['status'], 'unsupported')
        self.assertNotIn('proposed_definition', self.registry.get('candidate'))
