"""Exercise a durable directory-to-member plan using isolated PostgreSQL and synthetic HTTP."""
from datetime import date
from pathlib import Path
import os
import tempfile
import unittest
from uuid import uuid4

from rebuild.listings.date_range import observe, run
from rebuild.listings.nightly_roster import advance
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.institutions.sync import connect


ROOT = 'https://www.example.gov.br/directory'
SITES = ('https://www.example.gov.br/one', 'https://www.example.gov.br/two')
DAY = date(2026, 11, 17)
PROFILE = {'adapter': 'portal', 'hosts': ['www.example.gov.br'],
           'member_discovery': {'shared_hosts': ['www.example.gov.br'], 'official_suffixes': ['gov.br']},
           'directory': {'scope': 'fixture', 'navigation': [], 'container': 'div#directory', 'members': 'a',
                         'url_pattern': r'https://www[.]example[.]gov[.]br/(one|two)'}}


@unittest.skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class NightlyRosterTests(unittest.TestCase):
    def test_resumes_members_and_retries_only_a_transient_failure(self):
        calls = []
        root_task = ({'id': 'fixture-roster-' + uuid4().hex, 'kind': 'institution_directory',
                      'scope': 'fixture', 'branch': 'executive'}, ROOT, PROFILE)

        def network(url, method, body, headers, limit, deadline):
            calls.append(url)
            if url == ROOT:
                if calls.count(ROOT) == 2:
                    raise SourceFailure('transport_TimeoutError')
                raw = ('<div id="directory">' + ''.join(f'<a href="{site}">{site}</a>' for site in SITES) + '</div>').encode()
            elif url == SITES[0] and calls.count(SITES[0]) == 1:
                raise SourceFailure('transport_TimeoutError')
            else:
                raw = b'<h1>Concursos</h1>'
            return Response(url, raw, 200, {'content-type': 'text/html'})

        def activity(task, window, directory, cache, deadline):
            def fetcher(root, profile, directory, deadline, **kwargs):
                return OfficialFetch(root, profile, directory, deadline, network=network, **kwargs)

            return observe(task, window, directory, cache, deadline, fetch_class=fetcher)

        with tempfile.TemporaryDirectory(prefix='dentro-test-nightly-roster-') as path, connect() as connection:
            work = Path(path)
            window = DAY, DAY
            roster = run(connection, [root_task], window, 'roster', work, max_tasks=1, seconds=15, observer=activity)
            retry = run(connection, [root_task], window, 'roster', work, max_tasks=1, seconds=15,
                        retry_gaps=True, observer=activity)
            self.assertEqual(len(retry['failed_retries_with_preserved_evidence']), 1)
            results = [advance(connection, root_task, window, roster['run_id'], work, observation='members',
                               export_name=f'checkpoints-{uuid4().hex}.jsonl', observer=activity, max_tasks=1)
                       for _ in range(4)]
            self.assertEqual({row['run_id'] for row in results}, {results[0]['run_id']})
            self.assertEqual([row['state'] for row in results], ['pending', 'pending', 'partial', 'partial'])
            self.assertEqual([row['new_checkpoints'] for row in results], [1, 1, 1, 0])
            self.assertEqual(calls.count(SITES[0]), 2)
            self.assertEqual(calls.count(SITES[1]), 1)
            self.assertEqual(results[-1]['states'], {'partial': 2})
            self.assertEqual(results[-1]['retries_pending'], 0)
            unavailable = advance(connection, root_task, window, roster['run_id'], work / 'missing',
                                  observation='members', export_name=f'checkpoints-{uuid4().hex}.jsonl')
            self.assertEqual(unavailable['state'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
