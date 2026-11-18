"""Verify daily leases and reader checkpoints in isolated iaia PostgreSQL."""
from datetime import timedelta
from functools import partial
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import psycopg

from rebuild.listings import daily, daily_store, date_range
from rebuild.listings.range_http import OfficialFetch, Response
from rebuild.listings.routes import register, revoke
from rebuild.listings.runner import connect
from rebuild.listings.test_durable_handoff import AUTHORITY, configuration, graph, transport
from rebuild.blind.test_handoff import EVENT, ROOT


class InterruptedSettlement(psycopg.Connection):
    """Simulate connection loss after a reader commits its final checkpoint."""

    def execute(self, query, *args, **kwargs):
        result = super().execute(query, *args, **kwargs)
        if query.lstrip().startswith('UPDATE public.dentro_iaia_source_recheck_schedule'):
            raise ConnectionError('daily settlement interrupted')
        return result


@unittest.skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class DailyTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(connect())
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.today = self.connection.execute(
            "SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()[0]
        self.keys = []
        self.addCleanup(self._clear_schedules)

    def _clear_schedules(self):
        with self.connection.transaction():
            for table in ('source_recheck_observation', 'source_recheck_schedule'):
                self.connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE schedule_key=ANY(%s)', (self.keys,))

    def _enroll_range(self, name, day=None):
        root = 'daily-fixture-' + uuid4().hex
        url = 'https://' + name + '.example.org/'
        registry = self.work / (root + '.json')
        profiles = self.work / (root + '-profiles.json')
        registry.write_text(json.dumps({'roots': [{'id': root, 'kind': 'geographic_directory',
            'scope': 'synthetic official registry', 'branch': 'fixture', 'url': url}]}))
        profiles.write_text('{"version":1,"profiles":{}}')
        due = self.today if day is None else day
        key = daily.enroll_range(self.connection, registry, profiles, root, due, 3)
        self.assertEqual(daily.enroll_range(self.connection, registry, profiles, root, due, 3), key)
        self.keys.append(key)
        return key, url

    def _enroll_handoff(self, *, day=None, expired=False):
        source = 'daily-fixture-' + uuid4().hex
        inputs = configuration()
        due = self.today if day is None else day
        authority = dict(AUTHORITY, effective_from='0001-01-01', effective_until='9999-12-31')
        if expired:
            authority['effective_until'] = due.isoformat()
            inputs['handoff']['window'] = [due.isoformat(), due.isoformat()]
        register(self.connection, source, 'handoff', authority, inputs)
        key = daily.enroll_handoff(self.connection, source, 'handoff', due)
        self.keys.append(key)
        return key, source

    def _ready_now(self, key):
        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET available_at=clock_timestamp()-interval '1 second' WHERE schedule_key=%s''', (key,))

    def _expire(self, key):
        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET leased_until=clock_timestamp()-interval '1 second' WHERE schedule_key=%s''', (key,))

    def _range_observer(self, network):
        return partial(date_range.observe, fetch_class=partial(OfficialFetch, network=network))

    def test_claim_restart_fences_stale_settlement_and_preserves_receipt(self):
        key, _ = self._enroll_range('lease')
        first = daily_store.claim(self.connection)
        with connect() as competing:
            self.assertIsNone(daily_store.claim(competing))
            self.assertRaisesRegex(ValueError, 'still holds its lease',
                                   daily_store.set_enabled, competing, key, False)
            self._expire(key)
            self.assertFalse(daily_store.finish(self.connection, first, 'complete', {'old': True}, None))
            second = daily_store.claim(competing)
            self.assertEqual((second.key, second.day), (first.key, first.day))
            self.assertNotEqual(second.token, first.token)
            self.assertTrue(daily_store.finish(competing, second, 'complete', {'current': True}, None))
        self.assertIsNone(daily_store.claim(self.connection))
        self.assertEqual(self.connection.execute('''SELECT state,result FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s''', (key,)).fetchone(), ('complete', {'current': True}))

    def test_next_route_runs_while_first_retries_then_round_reuses_run_and_evidence(self):
        first, slow = self._enroll_range('slow', self.today - timedelta(days=1))
        second, ready = self._enroll_range('ready')
        calls = []

        def network(url, *_):
            status = 503 if url == slow and slow not in calls else 200
            calls.append(url)
            return Response(url, b'[{"id":1}]' if status == 200 else b'', status,
                            {'content-type': 'application/json'})

        observer = self._range_observer(network)
        failed = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((failed['schedule_key'], failed['state'], failed['result']['states']),
                         (first, 'pending', {'blocked': 1}))
        healthy = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((healthy['schedule_key'], healthy['state']), (second, 'complete'))
        self.assertEqual(daily.run_one(self.connection, self.work, range_observer=observer), {'state': 'idle'})
        original = self.work / failed['result']['checkpoint_file']
        blocked = original.read_bytes()
        self._ready_now(first)
        retried = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((retried['state'], retried['result']['run_id']), ('complete', failed['result']['run_id']))
        self.assertNotEqual(retried['result']['checkpoint_file'], original.name)
        self.assertEqual(original.read_bytes(), blocked)
        checkpoint = self.work / retried['result']['checkpoint_file']
        receipt = json.loads(checkpoint.read_bytes())
        self.assertEqual((receipt['attempt'], receipt['result']['state']), (2, 'checked'))
        self.assertEqual(calls, [slow, ready, slow])
        self.assertEqual(len(list((self.work / 'bodies').iterdir())), 1)

    def test_paused_routes_stay_idle_and_can_resume(self):
        key, _ = self._enroll_range('pause')
        daily_store.set_enabled(self.connection, key, False)
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
        daily_store.set_enabled(self.connection, key, True)
        self.assertEqual(daily_store.claim(self.connection).key, key)

    def test_range_still_blocked_after_its_only_retry_advances_due_day(self):
        key, url = self._enroll_range('permanent-gap')
        calls = []

        def network(requested, *_):
            calls.append(requested)
            return Response(requested, b'', 503, {})

        observer = self._range_observer(network)
        first = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual(first['state'], 'pending')
        self._ready_now(key)
        final = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((final['state'], final['result']['states']), ('incomplete', {'blocked': 1}))
        self.assertEqual(daily.run_one(self.connection, self.work, range_observer=observer), {'state': 'idle'})
        self.assertEqual(calls, [url, url])

    def test_revoked_and_expired_authority_cause_no_handoff_network(self):
        revoked, source = self._enroll_handoff()
        revoke(self.connection, source, 'handoff', 1, 'synthetic authorization withdrawal')
        expired, _ = self._enroll_handoff(expired=True, day=self.today - timedelta(days=3))

        def reject(*args, **kwargs):
            self.fail('An unauthorized scheduled handoff attempted network access')

        results = [daily.run_one(self.connection, self.work, handoff_fetcher=reject) for _ in range(2)]
        self.assertEqual({row['schedule_key'] for row in results}, {revoked, expired})
        self.assertTrue(all(row['state'] == 'unavailable' and 'scan_id' not in row['result'] for row in results))

    def test_lost_settlement_replays_completed_scan_and_later_observation_finds_extra(self):
        key, source = self._enroll_handoff(day=self.today - timedelta(days=2))
        calls = []
        with InterruptedSettlement.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as worker:
            with self.assertRaisesRegex(ConnectionError, 'settlement interrupted'):
                daily.run_one(worker, self.work, handoff_fetcher=transport(graph(), calls))
        self.assertEqual(calls, [ROOT, EVENT, ROOT + 'a.pdf', ROOT + 'b.pdf'])
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
        self._expire(key)

        replay_calls = []
        completed = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(), replay_calls))
        self.assertEqual(replay_calls, [])
        self.assertEqual((completed['state'], completed['result']['acquired_documents']), ('complete', 2))
        self._ready_now(key)
        unchanged = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(), replay_calls))
        self.assertEqual((unchanged['state'], unchanged['result']['acquired_documents']), ('complete', 2))
        self.assertNotEqual(unchanged['result']['scan_id'], completed['result']['scan_id'])
        self._ready_now(key)
        extra = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(extra=True), replay_calls))
        self.assertEqual((extra['state'], extra['result']['acquired_documents']), ('complete', 3))
        self.assertNotEqual(extra['result']['scan_id'], completed['result']['scan_id'])
        counts = self.connection.execute('''SELECT first_scan_id,count(*) FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s GROUP BY first_scan_id''', (source,)).fetchall()
        self.assertEqual(dict(counts), {completed['result']['scan_id']: 2, extra['result']['scan_id']: 1})
        self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s AND state='complete' ''', (key,)).fetchone(), (3,))
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
