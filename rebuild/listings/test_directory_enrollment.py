"""Verify dedicated and dynamically enrolled routes cannot acquire two daily claims."""
from datetime import date, datetime, timezone
from os import environ
from unittest import TestCase, skipUnless
import psycopg

from rebuild.inventory.authority_directories import directory_leads
from rebuild.listings import daily_store
from rebuild.listings.publisher_schedule_batch import enroll_inventory
from rebuild.listings.source_url_registry import _record


@skipUnless(environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated migrated database required')
class DirectoryEnrollmentTests(TestCase):
    def test_preexisting_static_route_and_repeat_enrollment(self):
        today = date(2060,11,25)
        window = daily_store.EnrollmentWindow(datetime(2060,11,25,tzinfo=timezone.utc),60)
        scopes = ['state:executive:12:-','state:executive:25:-']
        with psycopg.connect(environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as db:
            for scope in scopes:
                seed = directory_leads(scope,'diario')[0]
                url = seed['url']
                proof = dict(seed, root=url,verification='official_directory_and_dated_original',
                             edition_day=today.isoformat(), listing_sha256='1'*64,original_sha256='2'*64)
                _record(db,[scope],'diario','test-state',today,url,proof)
                if scope == scopes[0]:
                    target = {'root':{'id':'acre-official-diary'},'url':url}
                    daily_store.enroll(db,'range','acre-official-diary',target,today)
            self.assertEqual(enroll_inventory(db,'official-edition',today,1,window),1)
            self.assertEqual(enroll_inventory(db,'official-edition',today,1,window),0)
            stored,=db.execute("""SELECT target FROM dentro_iaia_source_recheck_schedule
                WHERE target#>>'{profile,protocol}'='scoped-edition-daily'""").fetchall()
            self.assertEqual(stored[0]['root']['scope'],scopes[1])
