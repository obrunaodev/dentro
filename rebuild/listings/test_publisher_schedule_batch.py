"""Exercise staggered national enrollment against isolated PostgreSQL."""

from datetime import datetime, timedelta, timezone
import os
import unittest
from zoneinfo import ZoneInfo

import psycopg

from rebuild.listings import daily_store, range_ciga
from rebuild.listings.publisher_schedule_batch import enroll_inventory
from rebuild.listings.source_ciga import entity_root
from rebuild.listings.source_url_registry import _record


@unittest.skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
class PublisherEnrollmentTests(unittest.TestCase):
    def test_first_and_subsequent_checks_preserve_proof_scope_and_existing_cadence(self):
        zone = ZoneInfo('America/Sao_Paulo')
        start = datetime.now(timezone.utc) - timedelta(minutes=5)
        due = start.astimezone(zone).date()
        window = daily_store.EnrollmentWindow(start, 30)
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as db:
            def register(n, age=0):
                scope = f'municipal:executive:42:42{n:05}'
                proof = {'verification': 'ciga_entity_and_dated_original', 'branch': 'executive',
                         'label': f'Prefeitura modelo {n}', 'entity_id': str(n)}
                _record(db, [scope], 'diario', 'publisher', due - timedelta(days=age), entity_root(str(n)), proof)
                return scope
            paused = register(811)
            key, = range_ciga.enroll(db, paused, due, 1)
            daily_store.set_enabled(db, key, False)
            scopes = [register(k) for k in range(812, 830)]
            stale = register(830, 31)
            updated = register(831)
            _record(db, [updated], 'diario', 'publisher', due, entity_root('832'), {'directory': 'lead'})
            self.assertEqual(enroll_inventory(db, 'ciga', due, 1, window), len(scopes))
            self.assertEqual(enroll_inventory(db, 'ciga', due, 1, window), 0)
            schedules = db.execute("""SELECT schedule_key,target,available_at,enabled FROM
                public.dentro_iaia_source_recheck_schedule WHERE target#>>'{root,scope}'=ANY(%s)""",
                (scopes + [paused, stale, updated],)).fetchall()
            self.assertEqual(len(schedules), len(scopes) + 1)
            for row_key, target, available, enabled in schedules:
                self.assertEqual(enabled, row_key != key)
                if enabled:
                    self.assertLessEqual(start, available)
                    self.assertLess(available, start + timedelta(seconds=30))
                    self.assertEqual(range_ciga.enroll(db, target['root']['scope'], due, 1), [row_key])
                else:
                    self.assertNotIn('daily_offset_seconds', target)
            job = daily_store.claim(db)
            self.assertIn(job.target['root']['scope'], scopes)
            self.assertTrue(daily_store.finish(db, job, 'complete', {'fixture': True}, None))
            available, next_day = db.execute('''SELECT available_at,due_day
                FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s''',(job.key,)).fetchone()
            seconds = job.target['daily_offset_seconds']
            expected = datetime.combine(due + timedelta(days=1), datetime.min.time(), zone)
            self.assertEqual((available, next_day), (expected + timedelta(seconds=seconds), expected.date()))

    def test_daily_sweep_advances_after_a_bad_proof_and_rechecks_on_the_next_local_day(self):
        from rebuild.listings.daily_registry_enrollment import RegistrySweep

        now = datetime(2055, 1, 4, 12, tzinfo=timezone.utc)
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as db:
            for n in range(900, 911):
                scope = f'municipal:executive:42:42{n:05}'
                proof = {'verification': 'ciga_entity_and_dated_original', 'branch': 'executive',
                         'label': f'Prefeitura modelo {n}', 'entity_id': str(n)}
                _record(db, [scope], 'diario', 'publisher', now.date(), entity_root(str(n)),
                        {**proof, 'branch': 'legislative'} if n == 900 else proof)
            sweep = RegistrySweep()
            report = sweep.advance(db, now)
            self.assertEqual(report['registry_enrollment'], {'ciga': 7})
            self.assertEqual([r['scope'] for r in report['held']], ['municipal:executive:42:4200900'])
            self.assertIsNone(sweep.advance(db, now + timedelta(seconds=10)))
            self.assertEqual(sweep.advance(db, now + timedelta(minutes=1))['registry_enrollment'], {'ciga': 3})
            _record(db, ['municipal:executive:42:4200900'], 'diario', 'publisher', now.date(),
                    entity_root('900'), {**proof, 'entity_id':'900'})
            midnight_utc = now + timedelta(hours=12)
            self.assertIsNone(sweep.advance(db, midnight_utc))
            self.assertEqual(sweep.advance(db, midnight_utc + timedelta(hours=3)),
                             {'registry_enrollment': {'ciga': 1}, 'held': []})
            self.assertIsNone(RegistrySweep().advance(db, midnight_utc + timedelta(hours=4)))
