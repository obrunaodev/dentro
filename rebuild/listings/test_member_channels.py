"""Verify durable publisher refresh against isolated PostgreSQL."""
from datetime import date, timedelta
import os
from pathlib import Path
import tempfile
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.institutions.source import digest
from rebuild.listings.member_channels import PBH_SOURCE, _match_members, institution_id, record_route_observation
from rebuild.listings.range_members import member_tasks
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, NAVIGATION
from rebuild.listings.range_store import commit
from rebuild.listings.runner import connect
from rebuild.listings.test_range_pbh_recruitment import index


DAY = date(2026, 11, 18)
PROFILE = {'directory': {'scope': 'test', 'container': 'div#directory', 'members': 'a',
                         'url_pattern': HOME + '[a-z]+'},
           'member_discovery': {}, 'supplements': [{'protocol': PBH_SOURCE}]}


class MemberChannelMatchingTests(TestCase):
    def test_one_publisher_filter_cannot_be_assigned_to_two_members(self):
        members = [{'url': HOME + 'saude', 'name': 'Saúde'},
                   {'url': HOME + 'outra-saude', 'name': 'Secretaria Municipal de Saúde'}]
        self.assertEqual(_match_members(members, [('970', 'Saúde')]), {})

    def test_institution_identity_is_directory_scoped_and_can_survive_url_changes(self):
        original = {'url': HOME + 'saude', 'native_key': 'saude'}
        moved = {**original, 'url': HOME + 'secretaria-de-saude'}
        self.assertEqual(institution_id('a', original), institution_id('a', moved))
        self.assertNotEqual(institution_id('a', original), institution_id('b', original))
        self.assertNotEqual(institution_id('a', original), institution_id('a', {'url': original['url']}))


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class ChannelRegistryTests(TestCase):
    def setUp(self):
        self.root = {'id': 'registry-' + uuid4().hex, 'kind': 'institution_directory'}
        self.root_id = self.root['id']
        self.connection = connect()
        self.addCleanup(self.connection.close)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.bodies = Path(temporary.name)
        self.members = [{'url': HOME + 'outro', 'name': 'Outro'}, {'url': HOME + 'saude', 'name': 'Saúde'}]
        raw = ('<div id="directory">' + ''.join(f'<a href="{m["url"]}">{m["name"]}</a>' for m in self.members)
               + '</div>').encode()
        key = digest(raw)
        (self.bodies / key).write_bytes(raw)
        self.directory = {'scope': 'test', 'url': HOME + 'estrutura', 'sha256': key, 'members': self.members}
        self.input_digest = digest(b'fixture')

    def _result(self, day, options):
        requests = [{'url': self.directory['url'], 'status': 200, 'sha256': self.directory['sha256']}]
        if options is not None:
            publisher = index(departments=[('All', 'Todos'), *options]).encode()
            key = digest(publisher)
            (self.bodies / key).write_bytes(publisher)
            requests.append({'url': ARCHIVE, 'parent': NAVIGATION[-2], 'status': 200, 'sha256': key, 'method': 'GET'})
        return {'root': self.root, 'root_url': HOME, 'window': [day.isoformat()] * 2, 'state': 'partial',
                'requests': requests, 'directory_coverage': self.directory}

    def _tasks(self, run, day):
        return member_tasks(self.connection, [(self.root, HOME, PROFILE)], run, (day, day), self.bodies)

    def test_refresh_replaces_removed_ids_with_changed_ids_and_withholds_failed_capture(self):
        for offset, options, expected in (
            (0, [('851', 'Saúde'), ('52', 'Outro')], ['52', '851']),
            (1, [('970', 'Saúde')], [None, '970']),
            (2, None, [None, None]),
        ):
            day = DAY + timedelta(days=offset)
            run = digest(uuid4().bytes)
            commit(self.connection, run, self.root_id, day, 1, self.input_digest, self._result(day, options))
            for _ in range(2):
                values = [task[2].get('shared_member_channel', {}).get('value') for task in self._tasks(run, day)]
                self.assertEqual(values, expected)
        snapshots = self.connection.execute('''SELECT snapshot->>'state', jsonb_array_length(snapshot->'routes')
            FROM public.dentro_iaia_member_route_observation WHERE root_id=%s AND source_key=%s ORDER BY window_start''',
                                            (self.root_id, PBH_SOURCE)).fetchall()
        self.assertEqual(snapshots, [('verified', 2), ('verified', 1), ('unavailable', 0)])

    def test_latest_failed_retry_retains_members_but_withholds_routes(self):
        run = digest(uuid4().bytes)
        result = self._result(DAY, [('851', 'Saúde'), ('52', 'Outro')])
        first = commit(self.connection, run, self.root_id, DAY, 1, self.input_digest, result)
        enrolled = self._tasks(run, DAY)
        self.assertTrue(all('shared_member_channel' in task[2] for task in enrolled))

        failed = {key: value for key, value in result.items() if key != 'directory_coverage'}
        failed['state'] = 'blocked'
        latest = commit(self.connection, run, self.root_id, DAY, 2, self.input_digest, failed)
        retained = self._tasks(run, DAY)
        self.assertEqual([task[0] for task in retained], [task[0] for task in enrolled])
        self.assertTrue(all('shared_member_channel' not in task[2] for task in retained))
        self.assertEqual([task[2]['member_source']['directory_receipt'] for task in retained], [first[2]] * 2)
        snapshots = self.connection.execute('''SELECT roster_attempt, roster_receipt, snapshot->>'state',
            snapshot->'evidence'->>'directory_receipt' FROM public.dentro_iaia_member_route_observation
            WHERE root_id=%s AND source_key=%s ORDER BY roster_attempt''', (self.root_id, PBH_SOURCE)).fetchall()
        self.assertEqual(snapshots, [(1, first[2], 'verified', first[2]), (2, latest[2], 'unavailable', first[2])])
        with self.assertRaisesRegex(ValueError, 'checkpoint is no longer current'):
            record_route_observation(self.connection, run, self.root_id, DAY, first, 'stale-source', {})

    def test_protocol_neutral_edges_support_multiple_members_and_publishers_with_immutable_replay(self):
        run = digest(uuid4().bytes)
        saved = commit(self.connection, run, self.root_id, DAY, 1, self.input_digest, self._result(DAY, None))
        first, second = [institution_id(self.root_id, member) for member in self.members]
        shared = {'version': 1, 'protocol': 'document-index', 'publisher_url': HOME + 'documentos', 'state': 'verified',
                  'evidence': {'directory_sha256': self.directory['sha256']}, 'routes': [
                      {'institution_id': first, 'selector': {'section': 'admission'}},
                      {'institution_id': second, 'selector': {'section': 'admission'}},
                  ]}
        alternate = {**shared, 'protocol': 'bulletin', 'publisher_url': HOME + 'diario', 'routes': [
            {'institution_id': first, 'selector': '001-A'},
        ]}

        def record(source, snapshot):
            return record_route_observation(self.connection, run, self.root_id, DAY, saved, source, snapshot)

        self.assertEqual(record('shared-publisher', shared), shared)
        self.assertEqual(record('alternate-publisher', alternate), alternate)
        self.assertEqual(record('shared-publisher', shared), shared)
        with self.assertRaisesRegex(ValueError, 'evidence changed within the same observation'):
            record('shared-publisher', {**shared, 'routes': []})
        self.assertEqual(record('shared-publisher', shared), shared)
        self.assertEqual(record('alternate-publisher', alternate), alternate)
