from postgres_fixtures import PostgreSQLFixture as LocalRepository
import tempfile
import unittest
from pathlib import Path

from app.review_pages import observation_page


class ReviewPagesTest(unittest.TestCase):
    def test_new_runs_do_not_hide_or_repeat_older_publications(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = LocalRepository(str(Path(directory) / 'review.db'))
            def record(titles):
                return repo.record_source_run('bh', {'source': 'bh', 'status': 'partial', 'checked_at': '2026-01-01',
                    'observations': [{'title': title, 'url': 'https://example.org/' + title, 'documents': [
                        {'url': 'https://example.org/prova.pdf', 'sha256': 'abc',
                         'pages': [{'page': 1, 'text': 'full PDF body'}]}]} for title in titles]})
            original = [str(index) for index in range(17)]
            run = record(original)
            first = observation_page(repo, limit=5, run_id=run)
            self.assertEqual(first['items'][0]['documents'][0]['extracted_pages'], 1)
            self.assertNotIn('pages', first['items'][0]['documents'][0])
            record(['new'])
            titles = [item['title'] for item in first['items']]
            cursor = first['next_cursor']
            while cursor is not None:
                page = observation_page(repo, before_id=cursor, limit=5, run_id=run)
                titles.extend(item['title'] for item in page['items'])
                cursor = page['next_cursor']
            self.assertEqual(titles, list(reversed(original)))

    def test_invalid_cursor_is_rejected_before_database_access(self):
        with self.assertRaises(ValueError):
            observation_page(None, before_id=-1)
        with self.assertRaises(ValueError):
            observation_page(None, limit=201)
