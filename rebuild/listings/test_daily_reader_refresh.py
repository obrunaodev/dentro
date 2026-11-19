"""Verify both daily consumers replay observations across reviewed reader refreshes."""
from datetime import date, datetime, timedelta, timezone
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_dou_store, daily_edition_store, daily_store, range_store
from rebuild.listings.date_range import run_identity, scheduled_window
from rebuild.listings.pilot_schedule import _refresh_reader


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class ReaderRefreshTests(unittest.TestCase):
    def test_settlement_records_the_claimed_target(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as connection:
            day = date(2040, 1, 10)
            root = {'id': uuid4().hex}
            target = {'root':root,'url':'https://www.in.gov.br/','profile':{'adapter':'dou'},'lookback':2}
            key = daily_store.enroll(connection,'range',root['id'],target,day)
            self.addCleanup(self._cleanup, key, root['id'])
            token = uuid4()
            connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
                SET lease_token=%s,leased_until=clock_timestamp()+interval '5 minutes' WHERE schedule_key=%s''',
                (token,key))
            job = daily_store.Claim(key,'range',target,day,day,token,None)
            retry = datetime.now(timezone.utc) + timedelta(minutes=5)
            self.assertTrue(daily_store.finish(connection,job,'pending',{'retry':True},retry))
            self.assertEqual(_refresh_reader(connection,key,target,dict(target,lookback=3)), 'update_deferred')
            self.assertEqual(connection.execute('''SELECT target,result
                FROM public.dentro_iaia_source_recheck_observation WHERE schedule_key=%s''', (key,)).fetchone(),
                (target,{'retry':True}))

    def test_unread_legacy_observation_keeps_its_original_reader_and_window(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as connection:
            day = date(2040, 1, 10)
            root = {'id': uuid4().hex}
            original = {'root':root, 'url':'https://www.in.gov.br/', 'profile':{'adapter':'dou'}, 'lookback':2}
            changed = dict(original, url='https://www.in.gov.br/leiturajornal', lookback=3)
            key = daily_store.enroll(connection,'range',root['id'],original,day)
            self.addCleanup(self._cleanup, key, root['id'])
            run, result, days = self._checkpoints(connection, original, day)
            connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_observation
                (schedule_key,observation_day,state,result,recorded_at)
                VALUES (%s,%s,'complete',%s,'1900-01-01 UTC')''', (key,day,Jsonb(result)))
            self.assertEqual(_refresh_reader(connection,key,original,changed), 'reader_updated')
            self._assert_readers(connection, key, day, run, days)

            # A receipt from the refreshed plan must never validate against the old observation.
            _, wrong, _ = self._checkpoints(connection, changed, day)
            connection.execute('''UPDATE public.dentro_iaia_source_recheck_observation SET result=%s
                WHERE schedule_key=%s AND observation_day=%s''', (Jsonb(wrong),key,day))
            connection.execute('DELETE FROM public.dentro_iaia_daily_edition_read WHERE schedule_key=%s', (key,))
            connection.execute('DELETE FROM public.dentro_iaia_daily_dou_read WHERE schedule_key=%s', (key,))
            with self.assertRaisesRegex(ValueError, 'scheduled official root'):
                daily_edition_store.unread(connection)
            with self.assertRaisesRegex(ValueError, 'scheduled plan'):
                daily_dou_store.discover(connection)

    def test_both_consumers_read_the_full_blind_bootstrap_window(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as connection:
            day = date(2040, 1, 10)
            root = {'id': uuid4().hex}
            target = {'root':root, 'url':'https://www.in.gov.br/', 'profile':{'adapter':'dou'}, 'lookback':2,
                      'scope_bootstrap': {'day': day.isoformat(), 'days': 5}}
            key = daily_store.enroll(connection,'range',root['id'],target,day)
            self.addCleanup(self._cleanup, key, root['id'])
            run, result, days = self._checkpoints(connection, target, day)
            self.assertEqual(days[0], day - timedelta(days=5))
            connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_observation
                (schedule_key,observation_day,state,result,target)
                VALUES (%s,%s,'complete',%s,%s)''', (key,day,Jsonb(result),Jsonb(target)))
            self._assert_readers(connection, key, day, run, days)

    def _checkpoints(self, connection, target, observation_day):
        root, url, profile = (target[key] for key in ('root','url','profile'))
        window, starting = scheduled_window(target, observation_day)
        days = [window[0]+timedelta(days=n) for n in range((window[1]-window[0]).days+1)]
        run = run_identity([(root,url,profile)],window,'daily-'+observation_day.isoformat(),blind=starting)
        for day in days:
            payload = dict(root=root,root_url=url,adapter=profile['adapter'],day=day.isoformat(),
                           window=[point.isoformat() for point in window],state='empty',gaps=[],publications=[])
            range_store.commit(connection,run,root['id'],day,1,
                               digest(canonical([root,url,profile,day.isoformat()])),payload)
        result = dict(run_id=run,root_id=root['id'],retries_pending=0,states={'empty':len(days)},task_count=len(days))
        return run, result, days

    def _assert_readers(self, connection, key, observed, run, days):
        for day in days:
            work = daily_edition_store.unread(connection)
            self.assertEqual((work['schedule'],work['day'],work['run']), (key,day,run))
            daily_edition_store.retain(connection,work,[])
        job = daily_dou_store.discover(connection)
        self.assertEqual(job, {'schedule_key':key,'observation_day':observed.isoformat(),'listings':0})

    def _cleanup(self, key, root):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as connection:
            for table in ('daily_edition_read','daily_dou_read','source_recheck_observation','source_recheck_schedule'):
                connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE schedule_key=%s', (key,))
            connection.execute('DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s', (root,))
