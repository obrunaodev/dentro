"""Check the CLI boundary before attempting database or network work."""

from datetime import date, timedelta
from pathlib import Path
from unittest import TestCase

from rebuild.listings.scheduled_backfill import backfill


class ScheduledBackfillTests(TestCase):
    def test_invalid_windows_and_budgets_fail_before_database_access(self):
        day = date(2026, 11, 1)
        for start, end, tasks, seconds in (
            (day, day - timedelta(days=1), 1, 60),
            (day, day + timedelta(days=31), 1, 60),
            (day, day, 11, 60),
            (day, day, 1, 181),
        ):
            with self.subTest(start=start, end=end, tasks=tasks, seconds=seconds):
                with self.assertRaisesRegex(ValueError, 'up to 31 dates'):
                    backfill(None, 'unused', start, end, Path('.'), tasks=tasks, seconds=seconds)
