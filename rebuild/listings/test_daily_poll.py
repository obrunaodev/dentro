"""Ensure the sequential worker drains due routes and still backs off while idle."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import TestCase

from rebuild.listings.daily import _poll


class DailyPollingTests(TestCase):
    def test_settled_and_retrying_work_does_not_delay_other_due_routes(self):
        outcomes = iter([{'state': 'complete'}, {'state': 'pending'}, {'state': 'lease_lost'},
                         {'state': 'idle'}, OSError(), OSError(), {'state': 'incomplete'}, OSError()])
        def observe():
            value = next(outcomes)
            if isinstance(value, OSError):
                raise value
            return value
        waits = []
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(StopIteration):
            _poll(observe, 60, waits.append)
        self.assertEqual(waits, [1, 1, 60, 60, 120, 240, 1, 120])

    def test_single_run_preserves_receipt_and_error_propagation(self):
        waits = []
        with redirect_stdout(StringIO()) as output:
            _poll(lambda: {'state': 'complete'}, None, waits.append)
        self.assertEqual(output.getvalue().strip(), '{"state": "complete"}')
        def offline():
            raise OSError('database offline')
        with self.assertRaisesRegex(OSError, 'database offline'):
            _poll(offline, None, waits.append)
        self.assertEqual(waits, [])
