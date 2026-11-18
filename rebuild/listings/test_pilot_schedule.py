"""Check the independently configured sources cover every applicable pilot branch."""
from datetime import date
import os
import tempfile
import unittest
from pathlib import Path
import json
from uuid import uuid4

import psycopg

from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.pilot_schedule import ROOTS, PROFILES, enroll_pilot


class PilotScheduleTests(unittest.TestCase):
    def test_pilot_sources_are_official_entrypoints_and_include_all_applicable_branches(self):
        roots = roots_and_profiles(ROOTS,PROFILES,[])
        scopes = {(root['scope'],root['branch']) for root,_,_ in roots}
        self.assertTrue({('mg_state','judiciary'),('mg_state','legislative'),('mg_state','executive'),
                         ('federal','judiciary'),('federal','executive'),('federal','legislative'),
                         ('bh_municipal','executive'),('bh_municipal','legislative'),
                         ('federal_and_mg_oversight','independent_oversight')} <= scopes)
        self.assertNotIn(('bh_municipal','judiciary'), scopes)
        self.assertEqual({profile['territory'] for _,_,profile in roots if profile.get('protocol')=='court-dspace'},
                         {'MG','DF'})
        self.assertEqual({profile['active_index_family'] for _,_,profile in roots
                          if profile.get('protocol')=='institution-active-index'}, {'pbh', 'mg'})

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'),'Isolated migrated database required')
    def test_reenrollment_preserves_original_due_date_and_paused_state(self):
        with tempfile.TemporaryDirectory() as temp, psycopg.connect(
                os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'],autocommit=True) as connection:
            registry = Path(temp)/'roots.json'
            root = {'id':uuid4().hex,'branch':'legislative','scope':'state','kind':'institution_portal',
                    'url':'https://www.almg.gov.br/'}
            registry.write_text(json.dumps({'roots':[root]}))
            def enroll(day):
                return enroll_pilot(connection,registry,PROFILES,day,2)[0]['schedule']
            self.assertEqual(enroll(date(2040,1,1)),'enrolled')
            self.assertEqual(enroll(date(2040,1,2)),'already_scheduled')
            self.assertEqual(enroll_pilot(connection,registry,PROFILES,date(2040,1,2),5)[0]['schedule'],
                             'configuration_differs')
            connection.execute("UPDATE public.dentro_iaia_source_recheck_schedule SET enabled=false WHERE target->'root'->>'id'=%s",(root['id'],))
            self.assertEqual(enroll(date(2040,1,2)),'paused')
