"""Exercise committed quota transactions through independent PostgreSQL 16 connections."""
from concurrent.futures import ThreadPoolExecutor
import os
import re
import secrets
from threading import Barrier
import unittest
import uuid

from rebuild.catalog.database import connect as connect_side

from rebuild.accounts import store
from rebuild.accounts.work_quota import (Limits, MAX_UPLOAD_BYTES, QuotaExceeded, Work, mark_dispatched,
                         reconcile_terminal, reserve, status)


class PostgreSQLQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not re.fullmatch(
            r'host=dentro-rebuild-b11-vpsquota[a-z0-9-]*-vps-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app',
            os.environ.get('DATABASE_DSN', ''),
        ):
            raise RuntimeError('A disposable vpsquota PostgreSQL instance is required')
        with connect_side('vps') as connection:
            version = connection.execute("SELECT current_setting('server_version_num')::integer").fetchone()[0]
            if not 160000 <= version < 170000:
                raise RuntimeError('PostgreSQL 16 is required')

    def setUp(self):
        self.owners = [self._account(), self._account()]
        self.limits = Limits(2, 100, 20, 60)

    def _account(self):
        login = 'work_quota_' + uuid.uuid4().hex[:16]
        password = secrets.token_urlsafe(24)
        with connect_side('vps') as connection:
            owner = store.create_account(connection, login, password, 'Quota fixture')
        token, csrf, _ = store.login_password(lambda: connect_side('vps'), login, password, None)
        return owner, token, csrf

    def _reserve(self, work, *, owner=0, request_id=None, limits=None):
        with connect_side('vps') as connection:
            return reserve(connection, *self.owners[owner][1:], request_id or uuid.uuid4(), work,
                           limits or self.limits)

    def _race(self, requests, limits):
        start = Barrier(len(requests))

        def compete(request):
            owner, request_id, work = request
            with connect_side('vps') as connection:
                start.wait(timeout=8)
                try:
                    return reserve(connection, *self.owners[owner][1:], request_id, work, limits)
                except QuotaExceeded:
                    return None

        with ThreadPoolExecutor(max_workers=len(requests)) as workers:
            return list(workers.map(compete, requests))

    def test_distinct_jobs_race_for_last_slot_and_both_owners_progress(self):
        work = [Work('refresh', 'mg-state', 1, 0), Work('history', 'contest-43', 1, 0)]
        jobs = [(owner, uuid.uuid4(), command) for owner in range(2) for command in work]
        results = self._race(jobs, Limits(1, 0, 10, 60))
        self.assertEqual(sum(result is not None for result in results[:2]), 1)
        self.assertEqual(sum(result is not None for result in results[2:]), 1)
        self.assertEqual(len({result.handle for result in results if result is not None}), 2)

    def test_distinct_uploads_race_for_last_bytes(self):
        jobs = [(0, uuid.uuid4(), Work('upload', f'object-{index}', 1, 60)) for index in range(2)]
        results = self._race(jobs, Limits(2, 100, 10, 60))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self._reserve(Work('upload', 'second-owner', 1, 100), owner=1).state, 'reserved')

    def test_equivalent_requests_share_owner_handle_with_distinct_private_status(self):
        command = Work('refresh', 'mg-state', 2, 0)
        first, alias = uuid.uuid4(), uuid.uuid4()
        jobs = [(0, first, command), (0, first, command), (0, alias, command), (1, alias, command)]
        policy = Limits(1, 0, 2, 60)
        results = self._race(jobs, policy)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])
        self.assertNotEqual(results[0].handle, results[3].handle)
        self.assertEqual(command.public_key(), ('refresh', 'mg-state', 2))
        self.assertEqual(self._reserve(command, request_id=alias, limits=policy), results[0])
        with self.assertRaises(store.Conflict):
            self._reserve(Work('refresh', 'mg-state', 3, 0), request_id=alias, limits=policy)
        with self.assertRaises(QuotaExceeded):
            self._reserve(command, limits=policy)
        with connect_side('vps') as connection:
            self.assertEqual(status(connection, self.owners[0][1], results[0].handle), results[0])
            for handle in (results[3].handle, uuid.uuid4()):
                with self.assertRaises(store.Denied):
                    status(connection, self.owners[0][1], handle)

    def test_only_unissued_expires_and_stale_reconciliation_cannot_release(self):
        policy = Limits(1, 100, 10, 60)
        command = Work('upload', 'object', 1, 100)
        initial_id, dispatch_id = uuid.uuid4(), uuid.uuid4()
        unused = self._reserve(command, request_id=initial_id, limits=policy)
        self._expire_fixture(unused.handle)
        with connect_side('vps') as connection:
            self.assertEqual(status(connection, self.owners[0][1], unused.handle).state, 'expired')
            with self.assertRaises(store.Conflict):
                mark_dispatched(connection, *self.owners[0][1:], unused.handle, dispatch_id)
        replacement = self._reserve(command, limits=policy)
        self.assertNotEqual(unused.handle, replacement.handle)
        self.assertEqual(self._reserve(command, request_id=initial_id, limits=policy).state, 'expired')
        with connect_side('vps') as connection:
            mark_dispatched(connection, *self.owners[0][1:], replacement.handle, dispatch_id)
        self._expire_fixture(replacement.handle)
        with self.assertRaises(QuotaExceeded):
            self._reserve(Work('refresh', 'work', 3, 0), limits=policy)
        with connect_side('vps') as connection:
            for owner, handle, dispatch in (
                (self.owners[0][0], unused.handle, dispatch_id),
                (self.owners[1][0], replacement.handle, dispatch_id),
                (self.owners[0][0], replacement.handle, uuid.uuid4()),
            ):
                with self.assertRaises(store.Denied):
                    reconcile_terminal(connection, owner, handle, dispatch, 'cancelled', None)
            self.assertEqual(status(connection, self.owners[0][1], replacement.handle).state, 'dispatched')

    def _expire_fixture(self, handle):
        with connect_side('vps') as connection:
            result = connection.execute('''UPDATE dentro_app_work_reservation
                SET expires_at=clock_timestamp()-interval '1 second' WHERE owner_id=%s AND handle=%s''',
                (self.owners[0][0], handle))
            self.assertEqual(result.rowcount, 1)

    def test_exact_completion_settles_bytes_and_replay_cannot_change_it(self):
        request = uuid.uuid4()
        command = Work('upload', 'file', 1, 100)
        reservation = self._reserve(command, request_id=request)
        handle, dispatch = reservation.handle, uuid.uuid4()
        owner, token, csrf = self.owners[0]
        with connect_side('vps') as connection:
            issued = mark_dispatched(connection, token, csrf, handle, dispatch)
            self.assertEqual(mark_dispatched(connection, token, csrf, handle, dispatch), issued)
            for byte_count in (0, 101):
                with self.assertRaises(store.Conflict):
                    reconcile_terminal(connection, owner, handle, dispatch, 'completed', byte_count)
            completed = reconcile_terminal(connection, owner, handle, dispatch, 'completed', 40)
            self.assertEqual(reconcile_terminal(connection, owner, handle, dispatch, 'completed', 40), completed)
            with self.assertRaises(store.Conflict):
                reconcile_terminal(connection, owner, handle, dispatch, 'failed', None)
        self.assertEqual(self._reserve(command, request_id=request), completed)
        self.assertEqual(self._reserve(command), completed)
        with self.assertRaises(store.Conflict):
            self._reserve(Work('upload', 'file', 1, 99))
        self._reserve(Work('upload', 'file-two', 1, 60))
        with self.assertRaises(QuotaExceeded):
            self._reserve(Work('upload', 'file-three', 1, 1))

    def test_competing_terminal_outcomes_cannot_both_release_the_same_dispatch(self):
        owner, token, csrf = self.owners[0]
        handle = self._reserve(Work('upload', 'file', 1, 100)).handle
        dispatch = uuid.uuid4()
        with connect_side('vps') as connection:
            mark_dispatched(connection, token, csrf, handle, dispatch)
        start = Barrier(2)

        def finish(outcome):
            with connect_side('vps') as connection:
                start.wait(timeout=8)
                try:
                    return reconcile_terminal(connection, owner, handle, dispatch, *outcome)
                except store.Conflict:
                    return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(finish, [('completed', 100), ('cancelled', None)]))
        committed = [result for result in results if result is not None]
        self.assertEqual(len(committed), 1)
        with connect_side('vps') as connection:
            self.assertEqual(status(connection, token, handle), committed[0])

    def test_dispatch_id_cannot_be_rebound_to_another_handle(self):
        first = self._reserve(Work('history', 'contest', 1, 0))
        second = self._reserve(Work('refresh', 'scope', 1, 0))
        _, token, csrf = self.owners[0]
        dispatch = uuid.uuid4()
        with connect_side('vps') as connection:
            issued = mark_dispatched(connection, token, csrf, first.handle, dispatch)
            with self.assertRaises(store.Conflict):
                mark_dispatched(connection, token, csrf, second.handle, dispatch)
            self.assertEqual(status(connection, token, first.handle), issued)
            self.assertEqual(status(connection, token, second.handle), second)

    def test_rollback_and_logout_leave_internal_reconciliation_exact(self):
        owner, token, csrf = self.owners[0]
        command = Work('upload', 'file', 1, 100)
        with connect_side('vps') as connection:
            with connection.transaction(force_rollback=True):
                result = reserve(connection, token, csrf, uuid.uuid4(), command, self.limits)
                mark_dispatched(connection, token, csrf, result.handle, uuid.uuid4())
            with self.assertRaises(store.Denied):
                status(connection, token, result.handle)
        first = self._reserve(command)
        dispatch = uuid.uuid4()
        with connect_side('vps') as connection:
            mark_dispatched(connection, token, csrf, first.handle, dispatch)
            store.logout(connection, token, csrf, all_sessions=True)
        with connect_side('vps') as connection:
            for read_or_write in (
                lambda: status(connection, token, first.handle),
                lambda: reserve(connection, token, csrf, uuid.uuid4(), command, self.limits),
                lambda: mark_dispatched(connection, token, csrf, first.handle, dispatch),
            ):
                with self.assertRaises(store.Denied):
                    read_or_write()
            connection.execute('UPDATE dentro_app_account SET disabled_at=clock_timestamp() WHERE owner_id=%s', (owner,))
            self.assertEqual(reconcile_terminal(connection, owner, first.handle, dispatch, 'cancelled', None).state,
                             'cancelled')

    def test_policy_payload_and_csrf_require_validated_bounds(self):
        for values in ((0, 0, 2, 1), (3, 0, 2, 1), (1, True, 2, 1), (1, 0, 2, 0)):
            with self.assertRaises(ValueError):
                Limits(*values)
        for values in (('refresh', 'scope/path', 1, 0), ('history', 'scope', 1, 2),
                       ('upload', 'scope', 1, 0), ('upload', 'scope', 1, MAX_UPLOAD_BYTES + 1),
                       ('upload', 'scope', True, 10)):
            with self.assertRaises(ValueError):
                Work(*values)
        command = Work('upload', 'scope', 1, MAX_UPLOAD_BYTES)
        with self.assertRaises(ValueError):
            command.public_key()
        with connect_side('vps') as connection:
            with self.assertRaises(store.Denied):
                reserve(connection, self.owners[0][1], None, uuid.uuid4(), command, self.limits)
