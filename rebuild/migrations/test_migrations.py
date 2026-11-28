"""Validate migration manifest boundaries without a database or dependencies."""
from pathlib import Path
import tempfile
import unittest

from rebuild.migrations import migrate


class ManifestTests(unittest.TestCase):
    def load(self, files):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for name, body in files.items():
                (directory / name).write_text(body)
            return migrate.load_migrations(directory)

    def test_sorted_contiguous_versions_and_byte_digest(self):
        rows = self.load({'0002_second.sql': 'SELECT 2', '0001_first.sql': '-- why\nSELECT 1'})
        self.assertEqual([row[0] for row in rows], [1, 2])
        self.assertEqual(rows[0][1], '0001_first.sql')
        self.assertEqual(len(rows[0][2]), 64)
        self.assertNotEqual(rows[0][2], self.load({'0001_first.sql': '-- why\nSELECT 1\n'})[0][2])

    def test_rejects_invalid_names_missing_versions_and_transaction_control(self):
        inputs = [
            {}, {'migration.sql': 'SELECT 1'}, {'0000_zero.sql': 'SELECT 1'},
            {'0002_gap.sql': 'SELECT 2'},
            {'0001_one.sql': 'SELECT 1', '0001_duplicate.sql': 'SELECT 2'},
            {'0001_one.sql': 'SELECT 1', 'README.md': 'documentation'},
            {'0001_commit.sql': '-- escape\nCOMMIT'}, {'0001_begin.sql': 'BEGIN'},
            {'0001_empty.sql': ''}, {'0001_rollback.sql': 'ROLLBACK'},
        ]
        for files in inputs:
            with self.subTest(files=files), self.assertRaises(ValueError):
                self.load(files)


if __name__ == '__main__':
    unittest.main()
