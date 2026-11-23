"""Exercise shared scope planning and the first-run scheduler boundary."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import psycopg
from rebuild.accounts.scope_demand import demands
from rebuild.listings import daily
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.scope_onboarding import activate, resolve
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_store import commit
from rebuild.listings.source_url_registry import current, record_checkpoint, record_dossier_event


class ScopePlanTests(unittest.TestCase):
    def test_preferences_emit_only_public_scope_keys(self):
        settings = {'scopes': [{'level': 'federal', 'powers': ['judiciary']},
                               {'level': 'municipal', 'powers': ['executive']}],
                    'states': [{'uf': '31', 'cities': ['3106200']}, {'uf': '53', 'cities': []}],
                    'careers': ['ti']}
        self.assertEqual(list(demands(settings)), ['federal:judiciary:-:-', 'municipal:executive:31:3106200'])
        self.assertEqual(list(demands(settings | {'careers': []})), list(demands(settings)))

    def test_sources_follow_registry_territory_and_power(self):
        def ids(scope):
            return {root['id'] for root, _, _ in resolve(scope, ROOTS, PROFILES)}

        self.assertIn('federal-publication-discovery', ids('federal:judiciary:-:-'))
        self.assertNotIn('federal-executive', ids('federal:judiciary:-:-'))
        self.assertIn('df-sinj-dodf', ids('state:executive:53:-'))
        self.assertNotIn('df-sinj-dodf', ids('state:legislative:53:-'))
        self.assertIn('df-legislative-dcl', ids('state:legislative:53:-'))
        self.assertIn('df-independent-tcdf-sinj', ids('state:independent:53:-'))
        self.assertIn('mg-publication', ids('state:legislative:31:-'))
        self.assertNotIn('mg-active-recruitment', ids('state:legislative:31:-'))
        self.assertIn('bh-active-recruitment', ids('municipal:executive:31:3106200'))
        self.assertEqual(ids('municipal:executive:31:3118601'), set())
        for scope in ('municipal:judiciary:31:3106200', 'municipal:executive:53:5300108',
                      'municipal:legislative:26:2605459'):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                ids(scope)

    def test_shared_publisher_excludes_inapplicable_registry_scopes(self):
        from rebuild.listings.source_url_registry import scopes_for

        policy = {'scope_bindings': {'locations': [
            dict(level='municipal', uf='31', city='3106200'),
            dict(level='municipal', uf='53', city='5300108'),
            dict(level='state', uf='53')]},
            'branch_bindings': {'publisher': ['executive', 'judiciary']}}
        self.assertEqual(scopes_for({'scope': 'locations', 'branch': 'publisher'}, policy),
                         ['municipal:executive:31:3106200', 'state:executive:53:-', 'state:judiciary:53:-'])



@unittest.skipUnless(os.getenv('DENTRO_TEST_SCOPE_DSN'), 'Fresh isolated iaia database required')
class ScopeActivationTests(unittest.TestCase):
    def test_added_city_reuses_verified_publisher_and_queues_other_routes(self):
        scope = 'municipal:executive:31:3106200'
        other = 'municipal:executive:31:3118601'
        entry, = [entry for entry in resolve(scope, ROOTS, PROFILES) if entry[2]['adapter']=='dom']
        root,url,profile = entry
        target = dict(root=root,url=url,profile=profile)
        today = date(2026,11,20)
        with psycopg.connect(os.environ['DENTRO_TEST_SCOPE_DSN'], autocommit=True) as connection:
            for configured, _, _ in resolve(scope, ROOTS, PROFILES):
                self.addCleanup(self._cleanup, configured['id'], [dict(scope=scope),dict(scope=other)])
            for index in range(2):
                day = today + timedelta(days=index)
                run = digest(canonical(['registry fixture',day.isoformat()]))
                payload = dict(root=root,root_url=url,adapter='dom',state='checked',
                               requests=[dict(url=url,status=200,sha256='a'*64)])
                commit(connection,run,root['id'],day,1,
                       digest(canonical([*entry,day.isoformat()])),payload)
                record_checkpoint(connection,ROOTS,target,run,day)
                record_checkpoint(connection,ROOTS,target,run,day)
            self.assertEqual([(kind, route) for kind,route,_ in current(connection,scope)], [('diario',url)])
            self.assertEqual(connection.execute('''SELECT count(*) FROM dentro_iaia_official_source_history
                WHERE scope=%s AND kind='diario' ''',(scope,)).fetchone(), (2,))
            rows = [dict(sequence=1,scope=scope),dict(sequence=2,scope=other)]
            observed = activate(connection,rows,ROOTS,PROFILES,today)
            self.assertEqual(observed[0]['known_routes'],[dict(kind='diario',url=url)])
            self.assertEqual(observed[0]['discovery_pending'],['orgao','banca'])
            self.assertEqual(observed[1]['discovery_pending'],['diario','orgao','banca'])
            self.assertEqual(activate(connection,rows,ROOTS,PROFILES,today),[])
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_iaia_official_source_discovery'
                ' WHERE scope=ANY(%s)',([scope,other],)).fetchone(),(5,))
            snapshot = {'contest_id':str(uuid4()), 'beneficiary':{'level':'municipal','power':'executive',
                        'jurisdiction_uf':'31','jurisdiction_city':'3106200'}}
            event = {'organizer':'fixture','id':'8','url':'https://example.org/concursos/8'}
            record_dossier_event(connection,snapshot,event,1,1,'b'*64)
            self.assertEqual(connection.execute('''SELECT state FROM dentro_iaia_official_source_discovery
                WHERE scope=%s AND kind='banca' ''',(scope,)).fetchone(), ('verified',))
            self.assertEqual({kind for kind,_,_ in current(connection,scope)},{'diario','banca'})
            replacement = event | {'url':'https://example.org/novo-evento/8'}
            record_dossier_event(connection,snapshot,replacement,2,1,'c'*64)
            self.assertEqual([url for kind,url,_ in current(connection,scope) if kind=='banca'],
                             [replacement['url']])
            self.assertEqual(connection.execute('''SELECT count(*) FROM dentro_iaia_official_source_history
                WHERE scope=%s AND kind='banca' ''',(scope,)).fetchone(), (2,))
            self.assertEqual(current(connection,other),[])

    def test_shared_initial_archive_finishes_before_incremental_check(self):
        root_id = 'scope-fixture-' + uuid4().hex
        registry = {'scope_bindings': {'sample': [{'level': 'state', 'uf': '31'}]},
                    'branch_bindings': {'publisher': ['executive', 'legislative']},
                    'roots': [{'id': root_id, 'url': 'https://example.gov.br/concursos',
                               'kind': 'institution_portal', 'scope': 'sample', 'branch': 'publisher'}]}
        profiles = {'version': 1, 'profiles': {root_id: {'adapter': 'portal',
                    'hosts': ['example.gov.br'], 'protocol': 'institution-active-index'}}}
        with (TemporaryDirectory() as folder,
              psycopg.connect(os.environ['DENTRO_TEST_SCOPE_DSN'], autocommit=True) as connection):
            work = Path(folder)
            root_path, profiles_path = work/'roots.json', work/'profiles.json'
            root_path.write_text(json.dumps(registry))
            profiles_path.write_text(json.dumps(profiles))
            today, = connection.execute(
                "SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
            initial = today - timedelta(days=1)
            rows = [{'sequence': 1, 'scope': 'state:executive:31:-'},
                    {'sequence': 2, 'scope': 'state:legislative:31:-'},
                    {'sequence': 3, 'scope': 'state:executive:33:-'}]
            self.addCleanup(self._cleanup, root_id, rows)
            activated = activate(connection, rows, root_path, profiles_path, initial)
            self.assertEqual([r['roots'] for r in activated],
                             [{root_id: 'scheduled'}, {root_id: 'already_scheduled'}, {}])
            self.assertEqual(activated[-1]['status'], 'official_roots_unqualified')
            self.assertEqual(activate(connection, rows, root_path, profiles_path, initial), [])

            windows = []
            def observer(task, window, directory, cache, deadline):
                root, url, profile, day = task
                windows.append(window)
                return {'root': root, 'root_url': url, 'adapter': profile['adapter'],
                        'state': 'checked', 'day': str(day), 'gaps': [], 'editions': [], 'publications': []}

            first = daily.run_one(connection, work, range_observer=observer)
            self.assertEqual(first['state'], 'complete')
            self.assertTrue(first['result']['scope_bootstrap'])
            connection.execute("UPDATE dentro_iaia_source_recheck_schedule SET available_at=clock_timestamp()")
            second = daily.run_one(connection, work, range_observer=observer)
            self.assertEqual(second['state'], 'complete')
            self.assertFalse(second['result']['scope_bootstrap'])
            self.assertEqual(windows, [(initial-timedelta(days=366),initial-timedelta(days=1)),
                                       (today-timedelta(days=2),today-timedelta(days=1))])

    def _cleanup(self, root_id, rows):
        with psycopg.connect(os.environ['DENTRO_TEST_SCOPE_DSN'], autocommit=True) as connection:
            with connection.transaction():
                for table in ('official_source_history','official_source_discovery'):
                    connection.execute(f'DELETE FROM dentro_iaia_{table} WHERE scope=ANY(%s)',
                                       ([item['scope'] for item in rows],))
                connection.execute('DELETE FROM dentro_iaia_scope_activation WHERE scope=ANY(%s)',
                                   ([item['scope'] for item in rows],))
                for table in ('source_recheck_observation', 'source_recheck_schedule'):
                    connection.execute(f"""DELETE FROM dentro_iaia_{table} WHERE schedule_key IN (
                        SELECT schedule_key FROM dentro_iaia_source_recheck_schedule WHERE target#>>'{{root,id}}'=%s)""",
                                       (root_id,))
                connection.execute('DELETE FROM dentro_iaia_date_range_checkpoint WHERE root_id=%s', (root_id,))
