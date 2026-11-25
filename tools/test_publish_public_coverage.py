import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tools.publish_public_coverage import publish


class CoveragePublicationTests(TestCase):
    def test_missing_repeated_old_and_internal_rows_leave_prior_snapshot_intact(self):
        keys = ["scope-a", "scope-b"]
        rows = [[key, "City", "SP", "enrolled"] for key in keys]
        def body(rows, day="25"):
            return json.dumps({"as_of": f"2026-11-{day}T12:00:00-03:00", "rows": rows}).encode()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cobertura.json"
            publish(path, body(rows), keys)
            for invalid in (body(rows[:1]), body([rows[0], rows[0]]), body(rows, "24"),
                            body([rows[0] + ["private receipt"], rows[1]])):
                with self.assertRaises(ValueError):
                    publish(path, invalid, keys)
                self.assertEqual(path.read_bytes(), body(rows))
            updated = [rows[0][:-1] + ["checked"], rows[1]]
            publish(path, body(updated, "26"), keys)
            self.assertEqual(path.read_bytes(), body(updated, "26"))
            self.assertEqual(list(path.parent.iterdir()), [path])
