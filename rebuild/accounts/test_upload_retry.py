"""Verify one exact durable retry and expired-lease recovery with real private services."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import time
import uuid

from rebuild.storage.test_conditional_put_runtime import _conditional_put, _finish
from rebuild.accounts import test_upload_absence as f44a, test_upload_quarantine as f42, test_upload_staging as f43
from rebuild.accounts import store, upload_quarantine as quarantine
from rebuild.accounts.upload_staging import DurableStageStore, INITIAL_GRACE_SECONDS, Stage, StageConflict


class DurableUploadRetryTests(f43.DurableUploadStageTests):
    def _lease(self, cap):
        with f43.connect_iaia() as connection:
            return connection.execute(f'SELECT retry_id,retry_expires_at FROM {f43.TABLE} WHERE {f43.REF}',
                                      f43._ref(cap)).fetchone()

    def _age_initial(self, cap):
        with f43.connect_iaia() as connection:
            connection.execute(f'''UPDATE {f43.TABLE} SET claimed_at=clock_timestamp()-make_interval(secs=>%s)
                WHERE {f43.REF}''', (INITIAL_GRACE_SECONDS + 1, *f43._ref(cap)))

    def _expire_retry(self, cap):
        with f43.connect_iaia() as connection:
            connection.execute(f'''UPDATE {f43.TABLE} SET retry_expires_at=clock_timestamp()-interval '1 second'
                WHERE {f43.REF} AND retry_id IS NOT NULL''', f43._ref(cap))

    def _cut_before_initial_put(self, *, age=True):
        cap = self._issue()
        process, _ = self._launch(cap, self.body, 'before-put')
        self._exit(process, expected=41)
        if age:
            self._age_initial(cap)
        return cap

    def test_one_exact_retry_after_grace_returns_quarantine_receipt(self):
        cap = self._cut_before_initial_put(age=False)
        with f42._s3_proxy() as (port, events):
            with self.assertRaises(quarantine.QuarantineAbsent):
                f43._send(self._gateway(proxy_port=port), cap, self.body)
            self.assertEqual(events, [('GET', 404)])
        self.assertEqual(self._lease(cap), (None, None))
        self._age_initial(cap)
        before = self._row(cap)
        expected = {'state': 'quarantined', 'byte_count': len(self.body)}

        def contender(port):
            try:
                return f43._send(self._gateway(proxy_port=port), cap, self.body)
            except (StageConflict, quarantine.QuarantineAbsent):
                return None

        with f42._s3_proxy() as (port, events), ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(contender, port) for _ in range(2)]
            self.assertIn(expected, [attempt.result(timeout=14) for attempt in attempts])
            self.assertEqual([event for event in events if event[0] == 'PUT'], [('PUT', 200)])
        after = self._row(cap)
        self.assertEqual(after[:4], before[:4])
        self.assertEqual((after[4], self._download(after)), ('quarantined', (200, self.body)))
        token, expires = self._lease(cap)
        self.assertEqual(token.version, 4)
        self.assertIsNotNone(expires)
        self._assert_vps_pending(cap)

    def test_retry_process_cut_before_put_exhausts_write_and_remains_pending(self):
        cap = self._cut_before_initial_put()
        retry, _ = self._launch(cap, self.body, 'before-put')
        self._exit(retry, expected=41)
        self.assertIsNotNone(self._lease(cap)[0])
        self._expire_retry(cap)
        before, lease = self._row(cap), self._lease(cap)
        recovery, result = self._launch(cap, self.body, 'get-only')
        self._exit(recovery)
        self.assertEqual(result.get(timeout=2), 'QuarantineAbsent')
        self.assertEqual((self._row(cap), self._lease(cap)), (before, lease))
        self.assertEqual((before[4], self._download(before)[0]), ('pending', 404))
        self._assert_vps_pending(cap)

    def test_retry_process_cut_after_put_allows_expired_get_only_recovery(self):
        cap = self._cut_before_initial_put()
        retry, _ = self._launch(cap, self.body, 'after-put')
        self._exit(retry, expected=42)
        before = self._row(cap)
        self.assertEqual((before[4], self._download(before)), ('pending', (200, self.body)))
        active, refused = self._launch(cap, self.body, 'get-only')
        self._exit(active)
        self.assertEqual(refused.get(timeout=2), 'StageConflict')
        self.assertEqual(self._row(cap), before)
        self._expire_retry(cap)
        lease = self._lease(cap)
        stage = Stage(before[1], before[2], before[3], *lease)
        tracker = DurableStageStore(f43.connect_iaia)
        for counterfeit, holder in ((replace(stage, retry_id=uuid.uuid4()), False),
                                    (replace(stage, retry_id=None, retry_expires_at=None), False), (stage, True)):
            with self.assertRaises(StageConflict):
                tracker.mark_quarantined(f43._ref(cap), before[0], counterfeit, time.monotonic() + 3,
                                         retry_holder=holder)
        self.assertEqual(self._row(cap), before)
        recovery, result = self._launch(cap, self.body, 'get-only')
        self._exit(recovery)
        self.assertEqual(result.get(timeout=2), {'state': 'quarantined', 'byte_count': len(self.body)})
        self.assertEqual((self._row(cap)[4], self._lease(cap)), ('quarantined', lease))
        self._assert_vps_pending(cap)

    def test_retry_holder_cannot_complete_when_lease_expires_on_the_row_lock(self):
        cap = self._cut_before_initial_put()
        retry, _ = self._launch(cap, self.body, 'after-put')
        self._exit(retry, expected=42)
        before, ref = self._row(cap), f43._ref(cap)
        with f43.connect_iaia() as connection:
            lease = connection.execute(f'''UPDATE {f43.TABLE}
                SET retry_expires_at=clock_timestamp()+interval '550 milliseconds' WHERE {f43.REF}
                RETURNING retry_id,retry_expires_at''', ref).fetchone()
        stage = Stage(before[1], before[2], before[3], *lease)
        tracker = DurableStageStore(f43.connect_iaia)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with f43.connect_iaia() as holder, f43.connect_iaia() as observer:
                observer.autocommit = True
                holder.execute(f'SELECT 1 FROM {f43.TABLE} WHERE {f43.REF} FOR UPDATE', ref)
                until = time.monotonic() + 0.8
                blocked = pool.submit(tracker.mark_quarantined, ref, before[0], stage, time.monotonic() + 3,
                                      retry_holder=True)
                while time.monotonic() < until:
                    waiting = observer.execute('SELECT EXISTS (SELECT 1 FROM pg_stat_activity '
                                               'WHERE %s=ANY(pg_blocking_pids(pid)))',
                                               (holder.info.backend_pid,)).fetchone()[0]
                    live = observer.execute('SELECT %s>clock_timestamp()', (lease[1],)).fetchone()[0]
                    if waiting and live:
                        break
                    time.sleep(0.01)
                else:
                    self.fail('A live retry holder did not wait on the exact PostgreSQL row lock')
                while observer.execute('SELECT %s>clock_timestamp()', (lease[1],)).fetchone()[0]:
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.01)
            with self.assertRaises(StageConflict):
                blocked.result(timeout=3)
        self.assertEqual(self._row(cap), before)

    def test_delayed_original_socket_cannot_replace_retry_or_complete_without_lease(self):
        cap = self._cut_before_initial_put(age=False)
        before = self._row(cap)
        target = f'/{before[0]}/{before[1]}'
        with _conditional_put(target, self.body, self.credentials[0], time.monotonic() + 10,
                              expect_continue=True) as original:
            original.send(self.body[:31])
            self._age_initial(cap)
            self.assertEqual(f43._send(self._gateway(), cap, self.body),
                             {'state': 'quarantined', 'byte_count': len(self.body)})
            self.assertIn(_finish(original, self.body[31:]), (409, 412))
        after = self._row(cap)
        self.assertEqual((after[4], self._download(after)), ('quarantined', (200, self.body)))
        with self.assertRaises(StageConflict):
            DurableStageStore(f43.connect_iaia).mark_quarantined(
                f43._ref(cap), before[0], Stage(before[1], before[2], before[3]), time.monotonic() + 3)
        self.assertEqual(self._row(cap), after)
        self._assert_vps_pending(cap)

    def test_wrong_body_scope_and_generic_404_do_not_consume_the_retry(self):
        cap = self._cut_before_initial_put()
        before = self._row(cap)
        with f42._s3_proxy() as (port, events):
            with self.assertRaises(StageConflict):
                f43._send(self._gateway(proxy_port=port), cap, self.changed)
            self.assertEqual(events, [])
        with self.assertRaises(StageConflict):
            DurableStageStore(f43.connect_iaia).claim(f43._ref(cap), self.buckets[1], before[2], before[3],
                                                     time.monotonic() + 3)
        body = b'generic untrusted 404'
        with f44a._serve(body, f44a._headers(body, **{'Content-Type': 'text/plain'})) as (port, calls):
            with self.assertRaises(quarantine.QuarantineError) as failure:
                f43._send(self._gateway(proxy_port=port), cap, self.body)
            self.assertIs(type(failure.exception), quarantine.QuarantineError)
            self.assertEqual(len(calls), 1)
        self.assertEqual((self._row(cap), self._lease(cap)), (before, (None, None)))

    def test_vps_revocation_after_grant_prevents_retry_put(self):
        cap = self._cut_before_initial_put()
        checks = []
        vps = self._vps

        def revoke_before_put(method, target, raw):
            checks.append(1)
            if len(checks) == 3:
                self.assertIsNotNone(self._lease(cap)[0])
                self._revoke(cap)
            return vps(method, target, raw)

        self.vps = self.enterContext(f42.serve(revoke_before_put))
        with f42._s3_proxy() as (port, events):
            with self.assertRaises(store.Denied):
                f43._send(self._gateway(proxy_port=port), cap, self.body)
            self.assertEqual(events, [('GET', 404)])
        row = self._row(cap)
        self.assertEqual((row[4], row[6], self._download(row)[0]), ('pending', None, 404))
        self.assertIsNotNone(self._lease(cap)[0])
        self._assert_vps_pending(cap)

    def test_lease_expiry_during_fresh_vps_check_prevents_retry_put(self):
        cap = self._cut_before_initial_put()
        checks = []
        vps = self._vps

        def expire_before_put(method, target, raw):
            checks.append(1)
            if len(checks) == 3:
                self.assertIsNotNone(self._lease(cap)[0])
                self._expire_retry(cap)
            return vps(method, target, raw)

        self.vps = self.enterContext(f42.serve(expire_before_put))
        with f42._s3_proxy() as (port, events):
            with self.assertRaises(StageConflict):
                f43._send(self._gateway(proxy_port=port), cap, self.body)
            self.assertEqual(events, [('GET', 404)])
        row = self._row(cap)
        self.assertEqual((row[4], row[6], self._download(row)[0]), ('pending', None, 404))
        self._assert_vps_pending(cap)

    def test_vps_revocation_after_retry_put_prevents_completion(self):
        cap = self._cut_before_initial_put()
        with f42._s3_proxy(after_put=lambda: self._revoke(cap)) as (port, events):
            with self.assertRaises(store.Denied):
                f43._send(self._gateway(proxy_port=port), cap, self.body)
            self.assertEqual(events, [('GET', 404), ('PUT', 200), ('GET', 200)])
        self._expire_retry(cap)
        with self.assertRaises(store.Denied):
            f43._send(self._gateway(), cap, self.body)
        row = self._row(cap)
        self.assertEqual((row[4], row[6], self._download(row)), ('pending', None, (200, self.body)))
        self._assert_vps_pending(cap)
