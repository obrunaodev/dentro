"""Exercise the assembled source worker's federal reader without production credentials."""
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import psycopg

from rebuild.blind.test_handoff import receipt as http_receipt
from rebuild.blind.test_handoff_directory import POLICY, ROOT
from rebuild.institutions.source import canonical, digest
from rebuild.listings.daily import _acquire_handoffs
from rebuild.listings.daily_notice_handoff import advance_federal_directories


class FederalWorkerBundleTests(TestCase):
    def test_configured_reader_delivers_fresh_and_cached_federal_handoffs(self):
        day = date(2032, 11, 10)
        root = {'id': 'federal-publication-discovery'}
        profile = {'adapter': 'dou'}
        result = {'root': root, **profile, 'day': day.isoformat(), 'window': [day.isoformat()] * 2}
        checkpoint = {'result': result, 'receipt_digest': digest(canonical(result)),
                      'input_digest': 'a' * 64, 'run_id': 'b' * 64}
        receipt = {'run_id': checkpoint['run_id'], 'checkpoint_file': 'checked.jsonl', 'root_id': root['id']}
        configuration = {'policy': POLICY, 'roots': [{
            'url': ROOT, 'lane': 'federal', 'provenance_url': ROOT,
            'provenance_sha256': 'c' * 64, 'reason': 'Reviewed synthetic directory',
        }]}
        fetch = Mock(return_value=http_receipt(ROOT, '<p>Official directory</p>'))
        reader = partial(advance_federal_directories, configuration=configuration, fetcher=fetch)
        # An empty directory completes signed intake without looking up or writing a contest.
        database = Mock(spec_set=psycopg.Connection)
        with TemporaryDirectory() as directory:
            work = Path(directory)
            (work / receipt['checkpoint_file']).write_bytes(canonical(checkpoint) + b'\n')
            for _ in range(2):
                observed = dict(receipt)
                _acquire_handoffs(database, root, profile, (day, day), work, observed, None, reader)
                self.assertEqual(observed['institution_acquisition']['signed_delivery'],
                                 {'attempts': [], 'referrals': 0, 'unprocessed': 0})
            fetch.assert_called_once()
            self.assertEqual(database.mock_calls, [])
