"""Exercise actual HTTP, private transactions and session revocation on isolated PG16."""
from concurrent.futures import ThreadPoolExecutor
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener
import uuid

ROOT = Path(__file__).resolve().parents[2]

from rebuild.accounts import store
from rebuild.accounts.router import connect
from rebuild.accounts.security import COOKIE, token_digest
from rebuild.accounts.test_validation import valid_preferences
from rebuild.migrations.migrate import apply, load_migrations


class Browser:
    """Use real HTTP cookies with a separate browser jar for each test account."""
    def __init__(self, origin):
        self.origin, self.csrf = origin, ''
        self.jar = http.cookiejar.CookieJar()
        self.client = build_opener(HTTPCookieProcessor(self.jar))

    def request(self, path, value=None, method='GET', extra=None):
        raw = json.dumps(value).encode() if value is not None else None
        headers = {'Origin': self.origin, 'Content-Type': 'application/json', 'X-CSRF-Token': self.csrf}
        if extra:
            headers.update(extra)
        request = Request(self.origin + path, data=raw, method=method, headers=headers)
        try:
            result = self.client.open(request, timeout=12)
        except HTTPError as error:
            result = error
        with result:
            body = json.loads(result.read())
            if 'csrf_token' in body:
                self.csrf = body['csrf_token']
            return result.status, body, result.headers

    def cookie(self):
        return next(cookie.value for cookie in self.jar if cookie.name == COOKIE)


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        temporary = Path(cls.temporary.name)
        with connect() as connection:
            apply(connection, 'app', load_migrations(ROOT / 'rebuild/migrations/app'))
            assert connection.execute("SELECT count(*) FROM dentro_app_preference_geography WHERE level='uf'").fetchone()[0] > 0, 'Import the reviewed C1 snapshot first'
            suffix = uuid.uuid4().hex[:12]
            cls.logins = ['f1_ana_' + suffix, 'f1_bruno_' + suffix]
            cls.passwords = [secrets.token_urlsafe(24), secrets.token_urlsafe(24)]
            cls.owners = [store.create_account(connection, login, password, name)
                          for login, password, name in zip(cls.logins, cls.passwords, ['Ana', 'Bruno'])]
        token = temporary / 'transfer.json'
        token.write_text(json.dumps({'epoch': 1, 'key': secrets.token_hex(32)}))
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        cls.origin = f'http://127.0.0.1:{port}'
        environment = {**os.environ, 'APP_MODE': 'local', 'APP_ORIGIN': cls.origin,
                       'TRANSFER_TOKEN_FILE': str(token), 'PYTHONPATH': str(ROOT)}
        cls.environment = environment
        cls.log = (temporary / 'api.log').open('w+')
        cls.process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'rebuild.catalog.api:app', '--host', '127.0.0.1',
                                       '--port', str(port), '--no-access-log'], cwd=ROOT, env=environment,
                                      stdout=cls.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                if Browser(cls.origin).request('/api/health')[0] == 200:
                    return
            except URLError:
                pass
            if cls.process.poll() is not None:
                break
            time.sleep(0.05)
        cls.log.seek(0)
        failure = cls.log.read()
        cls.process.terminate()
        cls.process.wait(timeout=10)
        cls.log.close()
        cls.temporary.cleanup()
        raise AssertionError('Isolated API failed startup: ' + failure)

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait(timeout=10)
        cls.log.close()
        cls.temporary.cleanup()

    def login(self, index=0):
        browser = Browser(self.origin)
        status, result, headers = browser.request('/api/auth/login', {'login': self.logins[index], 'password': self.passwords[index]}, 'POST')
        self.assertEqual(status, 200, result)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.assertIn('SameSite=strict', headers['Set-Cookie'])
        return browser

    def saved_command(self, browser, preferences=None, name='Ana', profile='texto privado de Ana'):
        status, current, _ = browser.request('/api/account')
        self.assertEqual(status, 200)
        return {'revision': current['revision'], 'request_id': str(uuid.uuid4()), 'display_name': name,
                'profile_text': profile, 'preferences': preferences if preferences is not None else valid_preferences()}

    def test_a_unauthenticated_cross_origin_and_bad_password_denied(self):
        browser = Browser(self.origin)
        for path in ('/api/account', '/api/account/options'):
            self.assertEqual(browser.request(path)[0], 401)
        payload = {'login': self.logins[0], 'password': self.passwords[0]}
        self.assertEqual(browser.request('/api/auth/login', payload, 'POST', {'Origin': 'https://attacker.example'})[0], 403)
        self.assertEqual(browser.request('/api/auth/login', {**payload, 'password': 'incorrect'}, 'POST')[0], 401)
        self.assertEqual(browser.request('/api/auth/login', {'login': 'devadmin', 'password': '123456'}, 'POST')[0], 401)

    def test_b_profiles_persist_refresh_and_are_owner_scoped(self):
        ana, bruno = self.login(), self.login(1)
        ana_command = self.saved_command(ana)
        bruno_preferences = {'scopes': [{'level': 'state', 'powers': ['independent']}],
                             'states': [{'uf': '53', 'cities': ['5300108']}], 'careers': ['fiscal']}
        bruno_command = self.saved_command(bruno, bruno_preferences, 'Bruno', 'perfil privado de Bruno')
        for browser, value in ((ana, ana_command), (bruno, bruno_command)):
            self.assertEqual(browser.request('/api/account/preferences', value, 'PUT')[0], 200)
            self.assertEqual(browser.request('/api/account/preferences', value, 'PUT')[0], 200)
            changed = {**value, 'profile_text': 'conflicting replay'}
            self.assertEqual(browser.request('/api/account/preferences', changed, 'PUT')[0], 409)
        refreshed_ana, refreshed_bruno = self.login(), self.login(1)
        for browser, expected in ((refreshed_ana, ana_command), (refreshed_bruno, bruno_command)):
            status, profile, headers = browser.request('/api/account?owner_id=' + str(self.owners[1]))
            self.assertEqual(status, 200)
            self.assertEqual(profile['profile_text'], expected['profile_text'])
            self.assertEqual(profile['preferences'], expected['preferences'])
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertNotIn('owner_id', profile)
            self.assertNotIn('password_hash', profile)

    def test_c_rotation_logout_and_relogin_revoke_old_tokens(self):
        browser = self.login()
        old, old_csrf = browser.cookie(), browser.csrf
        self.assertEqual(browser.request('/api/auth/rotate', {}, 'POST')[0], 200)
        self.assertNotEqual(browser.cookie(), old)
        stolen = Browser(self.origin)
        self.assertEqual(stolen.request('/api/account', extra={'Cookie': COOKIE + '=' + old})[0], 401)
        self.assertEqual(browser.request('/api/auth/logout', {}, 'POST', {'X-CSRF-Token': old_csrf})[0], 401)
        old = browser.cookie()
        self.assertEqual(browser.request('/api/auth/login', {'login': self.logins[0], 'password': self.passwords[0]}, 'POST')[0], 200)
        self.assertEqual(stolen.request('/api/account', extra={'Cookie': COOKIE + '=' + old})[0], 401)
        current = browser.cookie()
        self.assertEqual(browser.request('/api/auth/logout', {}, 'POST')[0], 200)
        self.assertEqual(stolen.request('/api/account', extra={'Cookie': COOKIE + '=' + current})[0], 401)
        self.assertEqual(browser.request('/api/account')[0], 401)

    def test_d_expiry_and_stolen_session_revocation_preserve_other_account(self):
        first, stolen, bruno = self.login(), self.login(), self.login(1)
        with connect() as connection:
            connection.execute('''UPDATE dentro_app_account_session SET created_at=clock_timestamp()-interval '13 hours',
                expires_at=clock_timestamp()-interval '2 hours' WHERE token_digest=%s''', (token_digest(first.cookie()),))
        self.assertEqual(first.request('/api/account')[0], 401)
        current = self.login()
        self.assertEqual(current.request('/api/auth/logout-all', {}, 'POST')[0], 200)
        self.assertEqual(stolen.request('/api/account')[0], 401)
        self.assertEqual(stolen.request('/api/auth/rotate', {}, 'POST')[0], 401)
        self.assertEqual(bruno.request('/api/account')[0], 200)

    def test_e_limits_geography_and_csrf_enforced_by_server(self):
        browser = self.login()
        good = self.saved_command(browser)
        self.assertEqual(browser.request('/api/account/preferences', good, 'PUT', {'X-CSRF-Token': ''})[0], 401)
        variants = [
            {**good['preferences'], 'states': [{'uf': str(10+n), 'cities': []} for n in range(4)]},
            {**good['preferences'], 'states': [{'uf': '31', 'cities': ['3106200','3106705','3109006','3118601']}]},
            {**good['preferences'], 'states': [{'uf': '99', 'cities': []}]},
            {**good['preferences'], 'states': [{'uf': '31', 'cities': ['5300108']}]},
            {**good['preferences'], 'scopes': [{'level': 'municipal', 'powers': ['judiciary']}]},
            {**good['preferences'], 'states': [{'uf': '53', 'cities': ['5300108']}],
             'scopes': [{'level': 'municipal', 'powers': ['executive']}]},
            {**good['preferences'], 'states': [{'uf': '26', 'cities': ['2605459']}],
             'scopes': [{'level': 'municipal', 'powers': ['executive']}]},
        ]
        for preferences in variants:
            self.assertEqual(browser.request('/api/account/preferences', {**good, 'preferences': preferences}, 'PUT')[0], 400)
        self.assertEqual(browser.request('/api/account/preferences', {**good, 'owner_id': str(self.owners[1])}, 'PUT')[0], 400)
        self.assertEqual(browser.request('/api/account')[1]['revision'], good['revision'])
        self.assertEqual(browser.request('/api/account/preferences', {**good, 'profile_text': 'x'*40001}, 'PUT')[0], 413)

    def test_f_concurrent_replacements_serialize_and_replay(self):
        browser = self.login()
        first = self.saved_command(browser)
        second = {**first, 'request_id': str(uuid.uuid4()), 'display_name': 'Outro nome'}
        token, csrf = browser.cookie(), browser.csrf
        def save(value):
            other = Browser(self.origin)
            return other.request('/api/account/preferences', value, 'PUT', {'Cookie': COOKIE + '=' + token, 'X-CSRF-Token': csrf})[0]
        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(save, [first, second]))
        self.assertEqual(sorted(statuses), [200, 409])
        current = browser.request('/api/account')[1]
        replay = {**first, 'revision': current['revision'], 'request_id': str(uuid.uuid4())}
        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(save, [replay, replay]))
        self.assertEqual(statuses, [200, 200])
        self.assertEqual(browser.request('/api/account')[1]['revision'], current['revision'] + 1)

    def test_g_sourced_options_keep_df_and_career_groups_distinct(self):
        browser = self.login()
        status, options, _ = browser.request('/api/account/options?uf=53')
        self.assertEqual(status, 200)
        self.assertEqual(len(options['careers']), 8)
        self.assertEqual(next(state['kind'] for state in options['states'] if state['id'] == '53'), 'federal_district')
        self.assertEqual(options['cities'], [{'id': '5300108', 'name': 'Brasília', 'kind': 'federal_district_locality'}])
        self.assertEqual(browser.request('/api/account/options?uf=31&uf=53')[0], 400)

    def test_h_password_and_session_plaintext_are_not_persisted(self):
        browser = self.login()
        with connect() as connection:
            row = connection.execute('SELECT password_hash FROM dentro_app_account WHERE owner_id=%s', (self.owners[0],)).fetchone()
            self.assertNotIn(self.passwords[0], row[0])
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_app_account_session WHERE token_digest=%s', (browser.cookie(),)).fetchone()[0], 0)
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_app_account_session WHERE token_digest=%s', (token_digest(browser.cookie()),)).fetchone()[0], 1)

    def test_i_actual_public_startup_rejects_automatic_login(self):
        for value in ('true', '1', 'yes'):
            environment = {**self.environment, 'APP_MODE': 'public', 'APP_ORIGIN': 'https://dentro.example', 'DEV_AUTO_LOGIN': value}
            result = subprocess.run([sys.executable, '-m', 'uvicorn', 'rebuild.catalog.api:app', '--host', '127.0.0.1', '--port', '0', '--no-access-log'],
                                    cwd=ROOT, env=environment, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Invalid account deployment configuration', result.stderr)
            self.assertNotIn('Application startup complete', result.stderr)

    def test_j_disabled_account_revokes_existing_session_at_use(self):
        browser = self.login(1)
        try:
            with connect() as connection:
                connection.execute('UPDATE dentro_app_account SET disabled_at=clock_timestamp() WHERE owner_id=%s', (self.owners[1],))
            self.assertEqual(browser.request('/api/account')[0], 401)
            self.assertEqual(browser.request('/api/auth/rotate', {}, 'POST')[0], 401)
            other = Browser(self.origin)
            self.assertEqual(other.request('/api/auth/login', {'login': self.logins[1], 'password': self.passwords[1]}, 'POST')[0], 401)
        finally:
            with connect() as connection:
                connection.execute('UPDATE dentro_app_account SET disabled_at=NULL WHERE owner_id=%s', (self.owners[1],))

    def test_k_malformed_json_is_bounded_and_catalog_machine_auth_is_preserved(self):
        browser = self.login()
        for raw in (b'{"login":"a","login":"b","password":"x"}', b'{"revision":NaN}', b'[' * 1500, b'{"x":"\xff"}'):
            request = Request(self.origin + '/api/auth/login', data=raw, method='POST',
                              headers={'Origin': self.origin, 'Content-Type': 'application/json'})
            with self.assertRaises(HTTPError) as error:
                browser.client.open(request, timeout=10)
            self.assertEqual(error.exception.code, 400)
        self.assertEqual(browser.request('/api/catalog')[0], 200)
        # A candidate cookie cannot authorize machine delivery, even with a valid v1 body.
        fixture = json.loads((ROOT / 'rebuild/catalog/synthetic.json').read_text())
        self.assertEqual(browser.request('/transfer/v1/catalog', fixture, 'POST')[0], 409)

    def test_l_actual_public_login_sets_secure_cookie_and_has_no_auto_login(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        origin = f'http://127.0.0.1:{port}'
        environment = {**self.environment, 'APP_MODE': 'public', 'APP_ORIGIN': 'https://dentro.example', 'DEV_AUTO_LOGIN': 'false'}
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'rebuild.catalog.api:app', '--host', '127.0.0.1', '--port', str(port), '--no-access-log'],
                                   cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            browser = Browser(origin)
            while True:
                try:
                    self.assertEqual(browser.request('/api/account')[0], 401)
                    break
                except URLError:
                    if time.monotonic() >= deadline:
                        self.fail('Public-mode loopback test listener did not start')
                    time.sleep(0.05)
            self.assertEqual(browser.request('/api/auth/dev-login')[0], 404)
            status, _, headers = browser.request('/api/auth/login', {'login': self.logins[0], 'password': self.passwords[0]},
                                                  'POST', {'Origin': 'https://dentro.example'})
            self.assertEqual(status, 200)
            self.assertIn('; Secure', headers['Set-Cookie'])
            self.assertIn('; HttpOnly', headers['Set-Cookie'])
            self.assertIn('; SameSite=strict', headers['Set-Cookie'])
            self.assertEqual(browser.request('/api/account')[0], 401, 'Secure cookies must not return over HTTP')
        finally:
            process.terminate()
            process.wait(timeout=10)

    def test_m_exact_selection_limits_are_accepted(self):
        browser = self.login()
        preferences = valid_preferences()
        with connect() as connection:
            preferences['states'] = [{'uf': uf, 'cities': [row[0] for row in connection.execute('''SELECT ibge_code
                FROM dentro_app_preference_geography WHERE parent_id=%s ORDER BY ibge_code LIMIT 3''', ('ibge:uf:' + uf,)).fetchall()]}
                for uf in ('31', '35', '53')]
        self.assertEqual(len(preferences['states']), 3)
        self.assertEqual(len(preferences['states'][0]['cities']), 3)
        value = self.saved_command(browser, preferences)
        status, result, _ = browser.request('/api/account/preferences', value, 'PUT')
        self.assertEqual(status, 200, result)
        self.assertEqual(browser.request('/api/account')[1]['preferences'], preferences)

    def test_n_idempotency_identity_is_owner_scoped(self):
        ana, bruno = self.login(), self.login(1)
        request_id = str(uuid.uuid4())
        for browser, name in ((ana, 'Ana'), (bruno, 'Bruno')):
            value = {**self.saved_command(browser, name=name, profile='privado de ' + name), 'request_id': request_id}
            status, result, _ = browser.request('/api/account/preferences', value, 'PUT')
            self.assertEqual(status, 200, result)
            self.assertEqual(result['display_name'], name)
        with connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM dentro_app_preference_command WHERE request_id=%s', (request_id,)).fetchone()[0], 2)

    def test_o_malformed_csrf_is_denied_without_changing_profile_or_session(self):
        browser = self.login()
        before = browser.request('/api/account')[1]
        value = self.saved_command(browser)
        token = browser.cookie()
        for csrf in ('é', 'x', 'G'*64, '0'*63, '0'*65):
            for path, command, method in (('/api/account/preferences', value, 'PUT'),
                                           ('/api/auth/rotate', {}, 'POST'), ('/api/auth/logout', {}, 'POST'),
                                           ('/api/auth/logout-all', {}, 'POST')):
                with self.subTest(csrf=csrf, path=path):
                    self.assertEqual(browser.request(path, command, method, {'X-CSRF-Token': csrf})[0], 401)
        self.assertEqual(browser.cookie(), token)
        self.assertEqual(browser.request('/api/account')[1], before)
        self.assertEqual(browser.request('/api/auth/rotate', {}, 'POST')[0], 200)


if __name__ == '__main__':
    unittest.main()
