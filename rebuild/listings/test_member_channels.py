"""Verify durable publisher refresh against isolated PostgreSQL."""
from datetime import date, timedelta
import os
from pathlib import Path
import tempfile
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.institutions.source import digest
from rebuild.listings.member_channels import _match_members
from rebuild.listings.range_members import member_tasks
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, NAVIGATION
from rebuild.listings.range_store import commit
from rebuild.listings.runner import connect
from rebuild.listings.test_range_pbh_recruitment import index


class MemberChannelMatchingTests(TestCase):
    def test_one_publisher_filter_cannot_be_assigned_to_two_members(self):
        members = [{'url': HOME + 'saude', 'name': 'Saúde'},
                   {'url': HOME + 'outra-saude', 'name': 'Secretaria Municipal de Saúde'}]
        self.assertEqual(_match_members(members, [('970', 'Saúde')]), {})


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class ChannelRegistryTests(TestCase):
    def test_refresh_replaces_removed_ids_and_withholds_failed_capture(self):
        root = {'id': 'registry-' + uuid4().hex, 'kind': 'institution_directory'}
        profile = {'directory': {'scope': 'test', 'container': 'div#directory', 'members': 'a',
                                 'url_pattern': HOME + '[a-z]+'},
                   'member_discovery': {}, 'supplements': [{'protocol': 'pbh-recruitment'}]}
        members = [{'url': HOME + 'saude', 'name': 'Saúde'}, {'url': HOME + 'outro', 'name': 'Outro'}]
        members.sort(key=lambda item: item['url'])
        directory = HOME + 'estrutura'
        with connect() as connection, tempfile.TemporaryDirectory() as temporary:
            bodies = Path(temporary)
            raw = ('<div id="directory">' + ''.join(f'<a href="{m["url"]}">{m["name"]}</a>' for m in members)
                   + '</div>').encode()
            key = digest(raw)
            (bodies / key).write_bytes(raw)
            for offset, options, expected in (
                (0, [('851', 'Saúde'), ('52', 'Outro')], ['52', '851']),
                (1, [('970', 'Saúde')], [None, '970']),
                (2, None, [None, None]),
            ):
                day = date(2026, 11, 18) + timedelta(days=offset)
                run = digest(uuid4().bytes)
                requests = [{'url': directory, 'status': 200, 'sha256': key}]
                if options is not None:
                    publisher = index(departments=[('All', 'Todos'), *options]).encode()
                    publisher_key = digest(publisher)
                    (bodies / publisher_key).write_bytes(publisher)
                    requests.append({'url': ARCHIVE, 'parent': NAVIGATION[-2], 'status': 200,
                                     'sha256': publisher_key, 'method': 'GET'})
                result = {'root': root, 'root_url': HOME, 'window': [day.isoformat()] * 2, 'state': 'partial',
                          'requests': requests, 'directory_coverage': {
                              'scope': 'test', 'url': directory, 'sha256': key, 'members': members}}
                commit(connection, run, root['id'], day, 1, digest(b'fixture'), result)
                for _ in range(2):
                    tasks = member_tasks(connection, [(root, HOME, profile)], run, (day, day), bodies)
                    self.assertEqual([task[2].get('shared_member_channel', {}).get('value')
                                      for task in tasks], expected)
            snapshots = connection.execute('''SELECT snapshot->>'state',
                (SELECT count(*) FROM jsonb_object_keys(snapshot->'routes'))
                FROM public.dentro_iaia_member_channel_registry
                WHERE root_id=%s ORDER BY observation_day''', (root['id'],)).fetchall()
            self.assertEqual(snapshots, [('verified', 2), ('verified', 1), ('unavailable', 0)])
