"""Exercise the isolated official receiver over real HTTP and PostgreSQL 16."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from psycopg.errors import ForeignKeyViolation, LockNotAvailable

from rebuild.catalog import auth
from rebuild.catalog.availability_wire import VERSION as AVAILABILITY_VERSION
from rebuild.catalog.database import connect
from rebuild.catalog.lifecycle_correction import HEADER as CORRECTION_HEADER, correction_headers
from rebuild.catalog.lifecycle_wire import VERSION as LIFECYCLE_VERSION
from rebuild.catalog.official_receiver import lock_official_contest, receive_official
from rebuild.catalog.official_wire import AREA_FREE_VERSION, MULTIPAGE_VERSION, validate_envelope as validate_official_envelope
from rebuild.accounts.security import COOKIE
from rebuild.accounts.store import create_account
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.catalog.wire import validate_ack
from rebuild.delivery.contract import ContractError, canonical, digest

from rebuild.catalog.test_availability_wire import availability_observation, opening_snapshot
from rebuild.catalog.test_lifecycle_wire import historical_it_fixture, snapshot as lifecycle_snapshot
from rebuild.catalog.test_official_wire import _authority_hold, _multipage_reference, _reference, _retraction
from rebuild.catalog.test_replacement_wire import hold_payload, reviewed_payload


_ROOT = Path(__file__).resolve().parents[2]
_CATALOG = _ROOT / 'rebuild/catalog'
_REFERENCES = '/api/catalog/references'


def _id():
    return str(uuid.uuid4())


def _envelope(payload, sequence, version='2.0.0'):
    return {'schema_version': version, 'message_id': _id(), 'kind': 'catalog_revision',
            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
            'sequence': sequence, 'payload_digest': digest(payload), 'payload': payload}


def _demo(contest, sequence):
    payload = json.loads((_CATALOG / 'synthetic.json').read_bytes())['payload']
    return _envelope({**payload, 'contest_id': contest}, sequence, '1.0.0')


def _reference_at(contest, revision, scope=None):
    if scope is None:
        scope = {'kind': 'offering', 'act_id': _id(), 'offering_id': _id()}
    return {**_reference(), 'contest_id': contest, 'revision': revision, 'effective_scope': scope}


def _withdrawal(contest, revision, scope):
    return {**_retraction(), 'contest_id': contest, 'revision': revision, 'effective_scope': scope}


def _request(port, path, *, raw=None, headers=None, lose_ack=False):
    with closing(HTTPConnection('127.0.0.1', port, timeout=5)) as connection:
        connection.request('GET' if raw is None else 'POST', path, body=raw, headers=headers or {})
        with connection.getresponse() as response:
            received = {key.lower(): value for key, value in response.getheaders()}
            return response.status, None if lose_ack else response.read(), received


@contextmanager
def _running_api(directory, token, *, enable, preview=False, reviewed=False, pilot=False, mode='local'):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    runtime = Path(os.environ.get('DENTRO_CATALOG_TEST_RUNTIME', _ROOT))
    origin = f'http://127.0.0.1:{port}' if mode == 'local' else 'https://catalog.invalid'
    environment = {**os.environ, 'APP_MODE': mode, 'APP_ORIGIN': origin,
                   'PYTHONPATH': f'{runtime}:{_ROOT}', 'TRANSFER_TOKEN_FILE': str(token)}
    environment.pop('ENABLE_OFFICIAL_CATALOG_TRANSFER', None)
    environment.pop('ENABLE_OFFICIAL_REFERENCE_PREVIEW', None)
    environment.pop('ENABLE_REVIEWED_REPLACEMENT_PREVIEW', None)
    environment.pop('ENABLE_LOCAL_PILOT_CATALOG', None)
    if enable:
        environment['ENABLE_OFFICIAL_CATALOG_TRANSFER'] = '1'
    if preview:
        environment['ENABLE_OFFICIAL_REFERENCE_PREVIEW'] = '1'
    if reviewed:
        environment['ENABLE_REVIEWED_REPLACEMENT_PREVIEW'] = '1'
    if pilot:
        environment['ENABLE_LOCAL_PILOT_CATALOG'] = '1'
    with (directory / 'uvicorn.log').open('w+') as log:
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'rebuild.catalog.api:app', '--host', '127.0.0.1',
                                    '--port', str(port), '--no-access-log'], cwd=runtime,
                                   env=environment, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if _request(port, '/api/health')[0] == 200:
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                log.seek(0)
                raise AssertionError('Isolated API failed startup: ' + log.read())
            yield port
        finally:
            process.terminate()
            process.wait(timeout=10)


def _deliver(port, message, *, raw=None, lose_ack=False):
    path = auth.PATH if message['schema_version'] == '1.0.0' else auth.OFFICIAL_PATH
    raw = canonical(message) if raw is None else raw
    signed = auth.headers(raw, 'deliver', path=path, original=message)
    return _request(port, path, raw=raw, headers=signed, lose_ack=lose_ack)


def _login(port):
    login, password = 'ref_' + uuid.uuid4().hex, secrets.token_urlsafe(24)
    with connect('vps') as connection:
        create_account(connection, login, password, 'Reference tester')
    status, raw, headers = _request(port, '/api/auth/login', raw=canonical({'login': login, 'password': password}),
                                    headers={'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json'})
    if status != 200:
        raise AssertionError('Reference fixture could not sign in')
    cookie = headers['set-cookie'].split(';', 1)[0]
    if not cookie.startswith(COOKIE + '='):
        raise AssertionError('Reference fixture did not receive a session cookie')
    return {'Cookie': cookie}, json.loads(raw)['csrf_token']


def _contest_ids(port, path, *, headers=None):
    status, raw, _ = _request(port, path, headers=headers)
    if status != 200:
        raise AssertionError(raw)
    return {row['contest_id'] for row in json.loads(raw)['items']}


def _rows(query, *params):
    with connect('vps') as connection:
        return connection.execute(query, params).fetchall()


def _lane():
    rows = _rows("SELECT cursor,blocked_through FROM dentro_app_transfer_lane WHERE stream='iaia-events'")
    return rows[0] if rows else (0, 0)


def _receipt(sequence):
    rows = _rows('SELECT ack FROM dentro_app_transfer_inbox WHERE sequence=%s', sequence)
    return rows[0][0] if rows else None


def _history(contest):
    return [row[0] for row in _rows('''SELECT payload FROM dentro_app_official_catalog_revision
        WHERE contest_id=%s ORDER BY revision''', contest)]


def _projected(contest):
    return {str(offering): (str(act), reference, withdrawal) for offering, act, reference, withdrawal
            in _rows('''SELECT offering_id,act_id,reference_revision,withdrawal_revision
              FROM dentro_app_official_catalog_projection WHERE contest_id=%s''', contest)}


class OfficialReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        identity = r'host=dentro-rebuild-b11-e3vps[a-z0-9-]*-vps-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app'
        if not re.fullmatch(identity, os.environ.get('DATABASE_DSN', '')):
            raise unittest.SkipTest('Dedicated E3 VPS candidate PostgreSQL identity required')
        version = _rows("SELECT current_setting('server_version_num')::integer")[0][0]
        if not 160000 <= version < 170000:
            raise RuntimeError('PostgreSQL 16 is required')

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.token = self.directory / 'transfer.json'
        self.token.touch(mode=0o600)
        self.token.write_text(json.dumps({'epoch': 2, 'key': secrets.token_hex(32)}))
        self.enterContext(patch.dict(os.environ, {'TRANSFER_TOKEN_FILE': str(self.token)}))
        self.contest = _id()
        self.before = _lane()
        self.sequence = self.before[0] + 1

    def test_lifecycle_replays_and_moves_the_same_contest_to_closed_history(self):
        payload = lifecycle_snapshot(contest_id=self.contest)
        path = '/api/catalog/concursos'
        first = _envelope(payload, self.sequence, LIFECYCLE_VERSION)
        reference = _reference_at(self.contest, 1)
        second = _envelope(reference, self.sequence + 1)
        opening = {**payload['acts'][0], 'identity': {**payload['acts'][0]['identity'], 'identifier': '200/2026'},
                   'references': [payload['acts'][0]['identity']], 'lifecycle': 'finalized',
                   'published_on': '2026-11-17', 'facts': {'it_status': 'eligible', 'workplace_ufs': ['31']}}
        finalized = {**payload, 'revision': 2, 'lifecycle': 'finalized', 'acts': [*payload['acts'], opening],
                     'it_status': 'eligible', 'workplace_ufs': ['31']}
        third = _envelope(finalized, self.sequence + 2, LIFECYCLE_VERSION)

        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            self.assertEqual(_request(port, path)[0], 401)
            session, _ = _login(port)
            self.assertEqual(_deliver(port, first, lose_ack=True)[0], 200)
            self.assertEqual(json.loads(_deliver(port, first)[1]), _receipt(self.sequence))
            self.assertEqual(_deliver(port, second)[0], 200)
            status, raw, headers = _request(port, path, headers=session)
            self.assertEqual((status, headers['cache-control']), (200, 'no-store'))
            item, = [item for item in json.loads(raw)['items'] if item['contest_id'] == self.contest]
            self.assertEqual((item['revision'], item['lifecycle'], item['match']), (1, 'authorized', 'unresolved'))
            self.assertEqual(item['offering_id'], reference['effective_scope']['offering_id'])
            self.assertEqual(_deliver(port, third)[0], 200)
            live = json.loads(_request(port, path, headers=session)[1])['items']
            self.assertNotIn(self.contest, {item['contest_id'] for item in live})
            closed = json.loads(_request(port, path + '?history=1', headers=session)[1])['items']
            item, = [item for item in closed if item['contest_id'] == self.contest]
            self.assertEqual((item['revision'], item['lifecycle'], item['match']), (2, 'finalized', 'confirmed'))

    def test_local_pilot_opens_read_only_catalog_and_reference_without_a_session(self):
        lifecycle = _envelope(lifecycle_snapshot(contest_id=self.contest), self.sequence, LIFECYCLE_VERSION)
        reference = _reference_at(self.contest, 1)
        offering_id = reference['effective_scope']['offering_id']
        catalog, session_path = '/api/catalog/concursos', '/api/account'
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            self.assertEqual(_deliver(port, lifecycle)[0], 200)
            self.assertEqual(_deliver(port, _envelope(reference, self.sequence + 1))[0], 200)
            status, raw, headers = _request(port, '/api/catalog/access')
            access = json.loads(raw)
            self.assertEqual((status, access['access']), (200, 'pilot'))
            powers = {entry['label']: entry.get('powers') for entry in access['scope']}
            full = ['Executivo', 'Legislativo', 'Judiciário', 'Instituições independentes']
            self.assertEqual(powers, {'Federal': full, 'Estadual': full, 'Municipal': full[:2], 'Área': None})
            self.assertEqual(_request(port, session_path)[0], 401)
            self.assertEqual(_request(port, session_path + '/options')[0], 401)
            self.assertEqual(_request(port, f'{_REFERENCES}/{offering_id}')[0], 200)
            self.assertEqual(_request(port, _REFERENCES)[0], 200)
            status, raw, headers = _request(port, catalog)
            self.assertEqual((status, headers['cache-control'], json.loads(raw)['scope']), (200, 'no-store', 'pilot'))
            self.assertFalse(any(key == 'set-cookie' for key in headers))
            session, _ = _login(port)
            status, raw, _ = _request(port, catalog, headers=session)
            self.assertEqual((status, json.loads(raw)['scope']), (200, 'personal'))

        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True, mode='public') as port:
            self.assertEqual(json.loads(_request(port, '/api/catalog/access')[1])['access'], 'closed')
            self.assertEqual(_request(port, catalog)[0], 404)
            self.assertEqual(_request(port, f'{_REFERENCES}/{offering_id}')[0], 404)

    def test_pilot_area_switch_retains_territory_and_personal_matching(self):
        catalog = '/api/catalog/concursos'
        facts = [('ineligible', ['31']), ('eligible', ['35']), ('unresolved', None)]
        ids = []
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            for offset, (it_status, workplace_ufs) in enumerate(facts):
                payload = lifecycle_snapshot(contest_id=_id())
                payload.update(it_status=it_status, workplace_ufs=workplace_ufs)
                payload['acts'][0]['facts'] = {'it_status': it_status, 'workplace_ufs': workplace_ufs}
                envelope = _envelope(payload, self.sequence + offset, LIFECYCLE_VERSION)
                self.assertEqual(_deliver(port, envelope)[0], 200)
                ids.append(payload['contest_id'])

            non_it, outside, unknown = ids
            default = {row['contest_id']: row for row in json.loads(_request(port, catalog)[1])['items']}
            self.assertNotIn(non_it, default)
            self.assertNotIn(outside, default)
            self.assertEqual(default[unknown]['pending'], ['career', 'territory'])

            path = catalog + '?area=todas'
            broad = {row['contest_id']: row for row in json.loads(_request(port, path)[1])['items']}
            self.assertEqual(broad[non_it]['match'], 'confirmed')
            self.assertNotIn(outside, broad)
            self.assertEqual(broad[unknown]['pending'], ['territory'])
            self.assertEqual(_request(port, path + '&area=ti')[0], 400)

            session, _ = _login(port)
            personal = json.loads(_request(port, catalog, headers=session)[1])
            self.assertEqual(json.loads(_request(port, path, headers=session)[1]), personal)

    def test_national_scope_pages_signed_public_records_and_keeps_account_private(self):
        from rebuild.catalog.official_reader import authorized_snapshot
        from starlette.requests import Request
        catalog = '/api/catalog/concursos'
        suffix = uuid.uuid4().hex[:12]
        path = catalog + f'?abrangencia=brasil&area=todas&q=gestao%20regional%20{suffix}&etapa=authorized&ti=unresolved&limit=1'
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            expected = set()
            for offset in range(3):
                payload = lifecycle_snapshot(contest_id=_id())
                payload['beneficiary']['name'] = ('Gestão regional '+suffix) if offset < 2 else 'Outro órgão'
                payload['beneficiary'].update(level='municipal',jurisdiction_uf='42',jurisdiction_city='4204202')
                if offset < 2:
                    expected.add(payload['contest_id'])
                self.assertEqual(_deliver(port,_envelope(payload,self.sequence+offset,LIFECYCLE_VERSION))[0],200)
            defaults = _contest_ids(port,catalog+'?area=todas&limit=100')
            self.assertFalse(expected & defaults)
            matched, after = [], ''
            for _ in range(3):
                code, raw, _ = _request(port,path+after)
                self.assertEqual(code,200)
                page = json.loads(raw)
                self.assertEqual(page['scope'],'nationwide')
                matched.extend(item['contest_id'] for item in page['items'])
                if not page['next_cursor']:
                    break
                after = '&after='+page['next_cursor']
            self.assertEqual(len(matched),2)
            self.assertEqual(set(matched),expected)
            self.assertEqual(_request(port,path+'&abrangencia=brasil')[0],400)
            self.assertEqual(_request(port,path+'&q=another')[0],400)
            self.assertEqual(_request(port,'/api/account?abrangencia=brasil')[0],401)
            with patch.dict(os.environ,APP_MODE='local',ENABLE_OFFICIAL_PAGE_READER='1',
                            ENABLE_OFFICIAL_REFERENCE_PREVIEW='1',ENABLE_LOCAL_PILOT_CATALOG='1'):
                request = {'type':'http','headers':[],'query_string':b'abrangencia=brasil'}
                found, denied = authorized_snapshot(Request(request),matched[0])
                self.assertIsNone(denied)
                self.assertEqual(found['contest_id'],matched[0])
                self.assertEqual(authorized_snapshot(Request({**request,'query_string':b''}),matched[0])[1].status_code,404)
                self.assertEqual(authorized_snapshot(Request(request),_id())[1].status_code,404)
            session,_ = _login(port)
            personal = json.loads(_request(port,catalog,headers=session)[1])
            self.assertEqual(json.loads(_request(port,path,headers=session)[1])['scope'],'nationwide')
            self.assertEqual(json.loads(_request(port,catalog,headers=session)[1]),personal)

    def test_detached_correction_releases_identical_immutable_envelope(self):
        first = lifecycle_snapshot(contest_id=self.contest)
        previous = first['acts'][0]
        successor = {**previous, 'published_on': '2026-11-05',
                     'source': {**previous['source'], 'url': 'https://www.in.gov.br/web/dou/-/republicacao-1400',
                                'document_digest': '5' * 64}}
        latest = {**first, 'revision': 2, 'acts': [successor]}
        original = _envelope(first, self.sequence, LIFECYCLE_VERSION)
        correction = _envelope(latest, self.sequence + 1, LIFECYCLE_VERSION)
        proof = {'previous_payload_digest': original['payload_digest'], 'act_key': act_key(previous['identity']),
                 'before_document': previous['source']['document_digest'],
                 'after_document': successor['source']['document_digest'],
                 'before_publication': previous['published_on'], 'after_publication': successor['published_on']}
        raw = canonical(correction)
        signed = auth.headers(raw, 'deliver', path=auth.OFFICIAL_PATH, original=correction)
        genuine = correction_headers(correction, proof)
        wrong_predecessor = correction_headers(correction, {**proof, 'previous_payload_digest': '1' * 64})
        tampered = {**genuine, CORRECTION_HEADER: 'e30='}
        blocked = (signed, {**signed, **tampered}, {**signed, **wrong_predecessor})
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            self.assertEqual(_deliver(port, original)[0], 200)
            for headers in blocked:
                self.assertEqual(_request(port, auth.OFFICIAL_PATH, raw=raw, headers=headers)[0], 409)
                self.assertIsNone(_receipt(self.sequence + 1))
            transport = {**signed, **genuine}
            status, receipt, reply = _request(port, auth.OFFICIAL_PATH, raw=raw, headers=transport)
            self.assertEqual(status, 200)
            self.assertEqual(auth.verify_official_ack(receipt, reply, correction)['envelope_digest'],
                             digest(correction))
            self.assertEqual(_request(port, auth.OFFICIAL_PATH, raw=raw, headers=transport)[1], receipt)

    def test_historical_it_enrichment_remains_separate_from_current_vacancies(self):
        payload = lifecycle_snapshot(contest_id=self.contest)
        authorization = payload['acts'][0]
        proof = historical_it_fixture()
        enriched = {**authorization, 'facts': {'history_it': [proof]}}
        revision = {**payload, 'revision': 2, 'acts': [enriched]}
        opening = {**authorization, 'identity': {**authorization['identity'], 'identifier': '101/2026'},
                   'lifecycle': 'edital_published', 'references': [authorization['identity']],
                   'published_on': '2026-11-06', 'facts': {'it_status': 'ineligible'}}
        excluded = {**revision, 'revision': 3, 'acts': [enriched, opening],
                    'lifecycle': 'edital_published', 'it_status': 'ineligible'}
        path = '/api/catalog/concursos'
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            for offset, snapshot in enumerate((payload, revision)):
                self.assertEqual(_deliver(port, _envelope(snapshot, self.sequence + offset, LIFECYCLE_VERSION))[0], 200)
            current, = [row for row in json.loads(_request(port, path)[1])['items']
                        if row['contest_id'] == self.contest]
            citation = {key: proof[key] for key in ('role_title', 'exam_year', 'source_url')}
            self.assertEqual(current['history_it'], [citation])
            self.assertEqual((current['it_status'], current['match']), ('unresolved', 'unresolved'))
            self.assertIn('career', current['pending'])
            self.assertFalse(current['selection_eligible'])
            self.assertEqual(_deliver(port, _envelope(excluded, self.sequence + 2, LIFECYCLE_VERSION))[0], 200)
            self.assertNotIn(self.contest, _contest_ids(port, path))
            broad, = [row for row in json.loads(_request(port, path + '?area=todas')[1])['items']
                      if row['contest_id'] == self.contest]
            self.assertEqual((broad['history_it'], broad['it_status']), ([citation], 'ineligible'))
            self.assertNotIn('career', broad['pending'])

    def test_workplace_filter_uses_only_current_role_city_facts(self):
        cities = [('3110301', 'Caldas'), ('3304201', 'Resende')]
        with connect('vps') as connection:
            for code, name in cities:
                connection.execute("""INSERT INTO dentro_app_preference_geography
                    (geography_id,level,ibge_code,name,kind,parent_id,snapshot_digest,source_checked_at,source_url)
                    VALUES (%s,'locality',%s,%s,'municipality',%s,%s,clock_timestamp(),%s)
                    ON CONFLICT DO NOTHING""",
                    ('ibge:locality:' + code, code, name, 'ibge:uf:' + code[:2], 'a' * 64,
                     'https://servicodados.ibge.gov.br/api/v1/localidades/municipios'))
        payload = opening_snapshot(contest_id=self.contest)
        payload['workplace_ufs'] = ['31', '33']
        act = payload['acts'][0]
        act['facts'].update(workplace_ufs=payload['workplace_ufs'], workplace_cities=[code for code, _ in cities])
        updated = json.loads(json.dumps(payload))
        updated['revision'] = 2
        updated['acts'][0]['facts']['role_workplaces'] = [
            {'code': '1', 'title': 'Analista de Sistemas', 'city': '3304201', 'it': True},
            {'code': '2', 'title': 'Engenheiro de Minas', 'city': '3110301', 'it': False},
        ]
        base = '/api/catalog/concursos?limit=100&lotacao='
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            self.assertEqual(_deliver(port, _envelope(payload, self.sequence, LIFECYCLE_VERSION))[0], 200)
            self.assertNotIn(self.contest, _contest_ids(port, base + '3110301&area=todas'))
            self.assertEqual(_deliver(port, _envelope(updated, self.sequence + 1, LIFECYCLE_VERSION))[0], 200)
            self.assertIn(self.contest, _contest_ids(port, base + '3304201'))
            self.assertNotIn(self.contest, _contest_ids(port, base + '3110301'))
            self.assertIn(self.contest, _contest_ids(port, base + '3110301&area=todas'))

    def test_scope_bound_availability_withholds_both_area_filters_without_fabricating_history(self):
        payload = opening_snapshot(contest_id=self.contest)
        opening = payload['acts'][0]
        path = '/api/catalog/concursos'
        withheld = availability_observation(opening, state='withheld')

        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            self.assertEqual(_deliver(port, _envelope(payload, self.sequence, LIFECYCLE_VERSION))[0], 200)
            active = availability_observation(opening)
            first = _envelope({'contest_id': self.contest, 'observation': active},
                              self.sequence + 1, AVAILABILITY_VERSION)
            self.assertEqual(json.loads(_deliver(port, first)[1])['disposition'], 'applied')
            self.assertIn(self.contest, _contest_ids(port, path))
            current, = [item for item in json.loads(_request(port, path)[1])['items']
                        if item['contest_id'] == self.contest]
            self.assertEqual(current['availability'], {
                'observed_on': active['observed_on'], 'source_url': active['observation_source']['url'],
            })
            self.assertFalse(current['selection_eligible'])
            hold = _envelope({'contest_id': self.contest, 'observation': withheld},
                             self.sequence + 2, AVAILABILITY_VERSION)
            receipt = _deliver(port, hold)[1]
            self.assertEqual(json.loads(receipt)['disposition'], 'applied')
            self.assertEqual(_deliver(port, hold)[1], receipt)
            session, _ = _login(port)
            for headers in (None, session):
                for query in ('', '?area=todas', '?history=1'):
                    self.assertNotIn(self.contest, _contest_ids(port, path + query, headers=headers))
            delayed = {**active, 'observed_on': '2026-11-05'}
            for offset, evidence in enumerate((active, delayed), 3):
                message = _envelope({'contest_id': self.contest, 'observation': evidence},
                                    self.sequence + offset, AVAILABILITY_VERSION)
                self.assertEqual(json.loads(_deliver(port, message)[1])['disposition'], 'stale')
            unknown = _envelope({'contest_id': _id(), 'observation': active},
                                self.sequence + 5, AVAILABILITY_VERSION)
            self.assertEqual(json.loads(_deliver(port, unknown)[1])['disposition'], 'denied')
            newer = _envelope({'contest_id': self.contest, 'observation': {**active, 'observed_on': '2026-11-07'}},
                              self.sequence + 6, AVAILABILITY_VERSION)
            self.assertEqual(json.loads(_deliver(port, newer)[1])['disposition'], 'applied')
            self.assertIn(self.contest, _contest_ids(port, path + '?area=todas'))
            self.assertNotIn(self.contest, _contest_ids(port, path + '?history=1'))

    def test_verified_terminal_act_archives_availability_withheld_contest(self):
        payload = opening_snapshot(contest_id=self.contest)
        opening = payload['acts'][0]
        hold = {'contest_id': self.contest, 'observation': availability_observation(opening, state='withheld')}
        final = {**opening, 'identity': {**opening['identity'], 'identifier': 'Homologação 100/2026'},
                 'lifecycle': 'finalized', 'references': [opening['identity']], 'published_on': '2026-11-07'}
        terminal = {**payload, 'revision': 2, 'lifecycle': 'finalized', 'acts': [opening, final]}
        path = '/api/catalog/concursos'
        with _running_api(self.directory, self.token, enable=True, preview=True, pilot=True) as port:
            for offset, (data, version) in enumerate(((payload, LIFECYCLE_VERSION), (hold, AVAILABILITY_VERSION),
                                                       (terminal, LIFECYCLE_VERSION))):
                self.assertEqual(_deliver(port, _envelope(data, self.sequence + offset, version))[0], 200)
            self.assertNotIn(self.contest, _contest_ids(port, path))
            self.assertIn(self.contest, _contest_ids(port, path + '?history=1'))

    def test_reviewed_replacement_replays_and_exact_hold_hides_only_its_scope(self):
        payload = reviewed_payload()
        message = _envelope(payload,self.sequence,'2.2.0')
        scope = payload['effective_scope']
        path = '/api/catalog/reviewed'
        with _running_api(self.directory,self.token,enable=True,preview=True,reviewed=True) as port:
            self.assertEqual(_request(port,path)[0],401)
            auth_headers,_ = _login(port)
            status, ack, _ = _deliver(port,message)
            self.assertEqual(status,200)
            self.assertEqual(_deliver(port,message)[:2],(200,ack))
            status, raw, _ = _request(port,path,headers=auth_headers)
            self.assertEqual(status,200)
            matching, = [item for item in json.loads(raw)['items'] if item['contest_id']==payload['contest_id']]
            self.assertEqual(matching['offering'],payload['replacement']['offering'])
            wrong_interface = '/api/catalog/references/'+scope['offering_id']
            self.assertEqual(_request(port,wrong_interface,headers=auth_headers)[0],404)
            held = hold_payload(payload)
            wrong = _envelope({**held,'proof_id':'f'*64},self.sequence+1,'2.2.0')
            self.assertEqual(_deliver(port,wrong)[0],409)
            self.assertEqual(_lane()[0],self.sequence)
            self.assertEqual(_deliver(port,_envelope(held,self.sequence+1,'2.2.0'))[0],200)
            after = json.loads(_request(port,path,headers=auth_headers)[1])['items']
            self.assertFalse(any(item['contest_id']==payload['contest_id'] for item in after))

    def test_expired_replacement_receipt_stays_in_history_and_off_the_browser(self):
        expired = reviewed_payload(expired=True)
        current = reviewed_payload()
        with _running_api(self.directory,self.token,enable=True,reviewed=True) as port:
            self.assertEqual(_deliver(port,_envelope(expired,self.sequence,'2.2.0'))[0],200)
            self.assertEqual(_deliver(port,_envelope(current,self.sequence+1,'2.2.0'))[0],200)
            auth_headers,_ = _login(port)
            status, raw, _ = _request(port,'/api/catalog/reviewed',headers=auth_headers)
        self.assertEqual(status,200)
        displayed = {item['contest_id'] for item in json.loads(raw)['items']}
        self.assertIn(current['contest_id'],displayed)
        self.assertNotIn(expired['contest_id'],displayed)
        self.assertEqual(_history(expired['contest_id']),[expired])

    def test_replacement_only_returns_after_new_paired_review_and_exact_atomic_restore(self):
        first = reviewed_payload(expired=True)
        hold = hold_payload(first)
        fresh = reviewed_payload()['replacement']
        successor = {**first,'revision':3,'replacement':{**first['replacement'],
            'proof_id':'a'*64,'source_checked_at':fresh['source_checked_at'],
            'authority_expires_at':(datetime.now(timezone.utc)+timedelta(hours=23)).isoformat()}}
        target = self.sequence+2
        restored = _envelope(successor,target,'2.2.0')
        contest, path = first['contest_id'], '/api/catalog/reviewed'
        with _running_api(self.directory,self.token,enable=True,reviewed=True) as port:
            auth_headers,_ = _login(port)
            for payload in (first,hold):
                self.assertEqual(_deliver(port,_envelope(payload,self.sequence+payload['revision']-1,'2.2.0'))[0],200)
            self.assertNotIn(contest,{row['contest_id'] for row in json.loads(_request(port,path,headers=auth_headers)[1])['items']})
            old_proof = {**successor,'replacement':{**successor['replacement'],'proof_id':hold['proof_id']}}
            self.assertEqual(_deliver(port,_envelope(old_proof,target,'2.2.0'))[0],409)
            with connect('vps') as connection:
                with self.assertRaisesRegex(RuntimeError,'precommit'):
                    receive_official(connection,restored,fail_before_commit=True)
            self.assertEqual(_history(contest),[first,hold])
            status, ack, _ = _deliver(port,restored)
            self.assertEqual(status,200)
            self.assertEqual(_deliver(port,restored)[:2],(200,ack))
            item, = [row for row in json.loads(_request(port,path,headers=auth_headers)[1])['items']
                     if row['contest_id']==contest]
            self.assertEqual(item['offering'],successor['replacement']['offering'])
        scope = first['effective_scope']
        self.assertEqual(_projected(contest),{scope['offering_id']:(scope['act_id'],3,None)})
        self.assertEqual(_history(contest),[first,hold,successor])

    def test_historical_reference_requires_local_enable_and_live_session(self):
        payload = _reference_at(self.contest, 1)
        path = f"{_REFERENCES}/{payload['effective_scope']['offering_id']}"
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, _envelope(payload, self.sequence))[0], 200)
            for route in (path, _REFERENCES):
                self.assertEqual(_request(port, route)[0], 404)
        with _running_api(self.directory, self.token, enable=True, preview=True, mode='public') as port:
            for route in (path, _REFERENCES):
                self.assertEqual(_request(port, route)[0], 404)
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            for route in (path, _REFERENCES, _REFERENCES + '?limit=invalid'):
                self.assertEqual(_request(port, route)[0], 401)
            session, csrf = _login(port)
            self.assertEqual(_request(port, path + '?extra=1', headers=session)[0], 400)
            self.assertEqual(_request(port, '/api/catalog/references/not-a-uuid', headers=session)[0], 400)
            status, raw, headers = _request(port, path, headers=session)
            self.assertEqual((status, headers['cache-control'], headers['vary']), (200, 'no-store', 'Cookie'))
            view = json.loads(raw)
            self.assertEqual((view['kind'], view['contest_id'], view['revision']), ('historical_reference', self.contest, 1))
            self.assertIs(view['selection_eligible'], False)
            self.assertEqual(view['it_status'], payload['view']['it_status'])
            self.assertEqual(view['source']['source_url'], payload['source']['source_url'])
            self.assertEqual(set(view['source']), {'published_on', 'section', 'printed_page', 'source_url'})
            self.assertEqual(set(view['offering']), {'code', 'title', 'area', 'specialty'})
            self.assertEqual(_request(port, '/api/auth/logout', raw=b'{}', headers={**session,
                'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf})[0], 200)
            for route in (path, _REFERENCES):
                self.assertEqual(_request(port, route, headers=session)[0], 401)

    def test_multipage_reference_lost_ack_replays_to_the_signed_in_historical_projection(self):
        payload = _multipage_reference('dom_belo_horizonte')
        anchor = uuid.uuid4().int & ~255
        offering_id = str(uuid.UUID(int=anchor + 1))
        payload.update(contest_id=self.contest,
                       effective_scope={'kind': 'offering', 'act_id': _id(), 'offering_id': offering_id})
        payload['opening'].update(signed_on=None, act_date_evidence='printed_edition_year')
        payload['offering'].update(code=None, area=None, specialty=None)
        message = _envelope(payload, self.sequence, MULTIPAGE_VERSION)
        path = f'{_REFERENCES}/{offering_id}'
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            self.assertEqual(_deliver(port, message, lose_ack=True)[:2], (200, None))
            saved = _receipt(self.sequence)
            status, raw, supplied = _deliver(port, message)
            self.assertEqual((status, raw), (200, canonical(saved)))
            self.assertEqual(auth.verify_official_ack(raw, supplied, message), saved)
            self.assertEqual(_request(port, path)[0], 401)
            session, _ = _login(port)
            status, raw, _ = _request(port, path, headers=session)
            self.assertEqual(status, 200)
            view = json.loads(raw)
            self.assertIs(view['selection_eligible'], False)
            self.assertEqual(view['it_status'], payload['view']['it_status'])
            self.assertEqual(view['opening'], {'number': 1, 'edition_year': 2024, 'signed_on': None})
            self.assertEqual(view['offering'], {key: payload['offering'][key] for key in ('code', 'title', 'area', 'specialty')})
            self.assertEqual(view['source'], {
                'kind': 'dom_belo_horizonte', 'publication_id': '123', 'published_on': '2024-10-11',
                'source_url': 'https://dom-web.pbh.gov.br/visualizacao/ato/123',
                'page_count': 24, 'opening_page': 2, 'offering_page': 10,
            })
            status, raw, _ = _request(port, f'{_REFERENCES}?after={uuid.UUID(int=anchor)}&limit=1', headers=session)
            self.assertEqual((status, json.loads(raw)['items']), (200, [view]))
        self.assertEqual(_history(self.contest), [payload])

    def test_historical_reference_list_paginates_with_the_exact_reference_dto(self):
        # Adjacent UUIDs keep this fixture's page independent of existing references.
        anchor = uuid.uuid4().int & ~255
        offering_ids = [str(uuid.UUID(int=anchor + n)) for n in range(1, 32)]
        first_path = f'{_REFERENCES}?after={uuid.UUID(int=anchor)}'
        replacement = reviewed_payload()
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            session, _ = _login(port)
            for offset, offering_id in enumerate(offering_ids):
                scope = {'kind': 'offering', 'act_id': _id(), 'offering_id': offering_id}
                payload = _reference_at(_id(), 1, scope)
                self.assertEqual(_deliver(port, _envelope(payload, self.sequence + offset))[0], 200)
            self.assertEqual(_deliver(port, _envelope(replacement, self.sequence + 31, '2.2.0'))[0], 200)
            status, raw, headers = _request(port, first_path, headers=session)
            self.assertEqual((status, headers['cache-control'], headers['vary']), (200, 'no-store', 'Cookie'))
            first = json.loads(raw)
            self.assertEqual((first['limit'], first['next_cursor']), (30, offering_ids[29]))
            self.assertEqual([item['offering_id'] for item in first['items']], offering_ids[:30])
            for item in (first['items'][0], first['items'][-1]):
                exact = _request(port, f"{_REFERENCES}/{item['offering_id']}", headers=session)
                self.assertEqual((exact[0], json.loads(exact[1])), (200, item))
                self.assertIs(item['selection_eligible'], False)
                self.assertEqual(item['it_status'], 'unresolved')
            second_path = f"{_REFERENCES}?after={first['next_cursor']}&limit=1"
            second = json.loads(_request(port, second_path, headers=session)[1])
            self.assertEqual([item['offering_id'] for item in second['items']], offering_ids[30:])
            all_items = json.loads(_request(port, _REFERENCES + '?limit=100', headers=session)[1])['items']
            self.assertNotIn(replacement['effective_scope']['offering_id'], {item['offering_id'] for item in all_items})
            end_path = _REFERENCES + '?after=ffffffff-ffff-4fff-bfff-ffffffffffff'
            self.assertEqual(json.loads(_request(port, end_path, headers=session)[1]),
                             {'items': [], 'next_cursor': None, 'limit': 30})

    def test_historical_reference_list_rejects_invalid_page_inputs(self):
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            session, _ = _login(port)
            for query in ('limit=0', 'limit=101', 'limit=1&limit=2', 'limit=', 'limit=1.0',
                          'after=invalid', 'after=', f'after={_id()}&after={_id()}', 'extra=1'):
                with self.subTest(query=query):
                    self.assertEqual(_request(port, f'{_REFERENCES}?{query}', headers=session)[0], 400)

    def test_historical_list_omits_only_the_opening_link_on_the_active_card(self):
        anchor = uuid.uuid4().int & ~255
        opening_id, sibling_id = (str(uuid.UUID(int=anchor + n)) for n in (1, 2))
        opening_scope = {'kind': 'offering', 'act_id': _id(), 'offering_id': opening_id}
        sibling_scope = {**opening_scope, 'offering_id': sibling_id}
        payload = lifecycle_snapshot(contest_id=self.contest)
        final_act = {**payload['acts'][0], 'identity': {**payload['acts'][0]['identity'], 'identifier': '200/2026'},
                     'references': [payload['acts'][0]['identity']], 'lifecycle': 'finalized',
                     'published_on': '2026-11-17', 'facts': {'it_status': 'eligible', 'workplace_ufs': ['31']}}
        finalized = {**payload, 'revision': 2, 'lifecycle': 'finalized', 'acts': [*payload['acts'], final_act],
                     'it_status': 'eligible', 'workplace_ufs': ['31']}
        current = '/api/catalog/concursos?limit=100'
        listed = f'{_REFERENCES}?after={uuid.UUID(int=anchor)}&limit=1'
        exact = f'{_REFERENCES}/{opening_id}'
        lane = "UPDATE dentro_app_transfer_lane SET cursor=%s WHERE stream='iaia-events' RETURNING cursor"
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            self.assertEqual(_request(port, listed)[0], 401)
            session, _ = _login(port)
            for offset, (body, version) in enumerate((
                (_reference_at(self.contest, 1, sibling_scope), '2.0.0'),
                (_reference_at(self.contest, 2, opening_scope), '2.0.0'),
                (payload, LIFECYCLE_VERSION),
            )):
                self.assertEqual(_deliver(port, _envelope(body, self.sequence + offset, version))[0], 200)
            status, raw, _ = _request(port, current, headers=session)
            self.assertEqual(status, 200)
            item, = [item for item in json.loads(raw)['items'] if item['contest_id'] == self.contest]
            self.assertEqual(item['offering_id'], opening_id)
            status, raw, _ = _request(port, listed, headers=session)
            self.assertEqual((status, json.loads(raw)['items'][0]['offering_id']), (200, sibling_id))
            self.assertEqual(_request(port, exact, headers=session)[0], 200)
            cursor, _ = _lane()
            _rows(lane, cursor - 1)
            try:
                status, raw, _ = _request(port, listed, headers=session)
                self.assertEqual((status, json.loads(raw)['items'][0]['offering_id']), (200, opening_id))
            finally:
                _rows(lane, cursor)
            self.assertEqual(_deliver(port, _envelope(finalized, cursor + 1, LIFECYCLE_VERSION))[0], 200)
            status, raw, _ = _request(port, listed, headers=session)
            page = json.loads(raw)
            self.assertEqual((status, page['items'][0]['offering_id'], page['next_cursor']),
                             (200, opening_id, opening_id))

    def test_historical_reference_withholds_known_gap_and_withdrawal_after_replay(self):
        payload = _reference_at(self.contest, 1)
        path = '/api/catalog/references/' + payload['effective_scope']['offering_id']
        reference = _envelope(payload, self.sequence)
        skipped = _demo(_id(), self.sequence + 1)
        withdrawal = _envelope(_withdrawal(self.contest, 2, payload['effective_scope']), self.sequence + 2)
        listed = _REFERENCES + '?limit=100'
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            session, _ = _login(port)
            self.assertEqual(_request(port, path, headers=session)[0], 404)
            self.assertEqual(_deliver(port, reference)[0], 200)
            self.assertEqual(_request(port, path, headers=session)[0], 200)
            self.assertIn(self.contest, {item['contest_id'] for item in json.loads(_request(port, listed, headers=session)[1])['items']})
            self.assertEqual(_deliver(port, withdrawal)[0], 409)
            self.assertEqual(_request(port, path, headers=session)[0], 503)
            self.assertEqual(_request(port, listed, headers=session)[0], 503)
            self.assertEqual(_deliver(port, skipped)[0], 200)
            self.assertEqual(_deliver(port, withdrawal)[0], 200)
            self.assertEqual(_request(port, path, headers=session)[0], 404)
            self.assertEqual(_deliver(port, reference)[0], 200)
            self.assertEqual(_request(port, path, headers=session)[0], 404)
            self.assertNotIn(self.contest, {item['contest_id'] for item in json.loads(_request(port, listed, headers=session)[1])['items']})

    def test_historical_reference_withholds_incomplete_restored_lane_and_corrupt_binding(self):
        payload = _reference_at(self.contest, 1)
        path = '/api/catalog/references/' + payload['effective_scope']['offering_id']
        reference = _envelope(payload, self.sequence)
        lane = "WHERE stream='iaia-events'"
        listed = _REFERENCES + '?limit=100'
        with _running_api(self.directory, self.token, enable=True, preview=True) as port:
            session, _ = _login(port)
            self.assertEqual(_deliver(port, reference)[0], 200)
            cursor, blocked = _lane()
            _rows(f'UPDATE dentro_app_transfer_lane SET cursor=%s {lane} RETURNING cursor', cursor-1)
            try:
                for route in (path, listed):
                    self.assertEqual(_request(port, route, headers=session)[0], 503)
            finally:
                _rows(f'UPDATE dentro_app_transfer_lane SET cursor=%s {lane} RETURNING cursor', cursor)
            _rows(f'DELETE FROM dentro_app_transfer_lane {lane} RETURNING cursor')
            try:
                for route in (path, listed):
                    self.assertEqual(_request(port, route, headers=session)[0], 503)
            finally:
                _rows("INSERT INTO dentro_app_transfer_lane VALUES ('iaia-events',%s,%s) RETURNING cursor", cursor, blocked)
            update = 'UPDATE dentro_app_official_catalog_revision SET payload_digest=%s WHERE contest_id=%s RETURNING revision'
            _rows(update, 'f' * 64, self.contest)
            try:
                for route in (path, listed):
                    self.assertEqual(_request(port, route, headers=session)[0], 503)
            finally:
                _rows(update, reference['payload_digest'], self.contest)
            self.assertEqual(_request(port, path, headers=session)[0], 200)

    def test_signed_area_free_reference_preserves_receipt_history_and_authority_withdrawal(self):
        payload = _reference_at(self.contest,1)
        payload['offering']['area'] = None
        reference = _envelope(payload,self.sequence,AREA_FREE_VERSION)
        hold = _envelope(_authority_hold(payload),self.sequence+1,'2.1.0')
        path = _REFERENCES+'/'+payload['effective_scope']['offering_id']
        with _running_api(self.directory,self.token,enable=True,preview=True) as port:
            session, _ = _login(port)
            self.assertEqual(_deliver(port,{**reference,'schema_version':'2.0.0'})[0],409)
            self.assertEqual(_request(port,path,headers=session)[0],404)
            self.assertEqual(_deliver(port,reference,lose_ack=True)[:2],(200,None))
            status,raw,signed = _deliver(port,reference)
            self.assertEqual(status,200)
            saved = auth.verify_official_ack(raw,signed,reference)
            self.assertEqual(saved,_receipt(self.sequence))
            self.assertEqual(saved['schema_version'],AREA_FREE_VERSION)

            status,body,_ = _request(port,path,headers=session)
            self.assertEqual(status,200)
            presented = json.loads(body)
            self.assertIsNone(presented['offering']['area'])
            self.assertIs(presented['selection_eligible'],False)
            self.assertEqual(presented['it_status'], payload['view']['it_status'])
            status,body,_ = _request(port,_REFERENCES+'?limit=100',headers=session)
            self.assertEqual(status,200)
            self.assertIn(presented,json.loads(body)['items'])

            self.assertEqual(_deliver(port,hold)[0],200)
            self.assertEqual(_request(port,path,headers=session)[0],404)
            self.assertEqual(_deliver(port,reference)[1],canonical(saved))
            self.assertEqual(_request(port,path,headers=session)[0],404)
        self.assertEqual(_history(self.contest),[payload,hold['payload']])

    def test_default_receiver_keeps_v1_and_requires_explicit_v2_enable(self):
        expected = (b'7\ndeliver\nPOST\n/transfer/v1/catalog\niaia-events\ncatalog_revision\n100\n160\n'
                    b'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
        self.assertEqual(auth.assertion(b'abc', 'deliver', 100, 160, 7), expected)
        original = _envelope(_reference_at(self.contest, 1), self.sequence)
        with _running_api(self.directory, self.token, enable=False) as port:
            self.assertEqual(_deliver(port, original)[0], 404)
            self.assertEqual(_lane(), self.before)
            demo = _demo(self.contest, self.sequence)
            status, raw_ack, received = _deliver(port, demo)
        self.assertEqual(status, 200)
        context = auth.verify(raw_ack, received, 'ack', demo)
        self.assertEqual(validate_ack(json.loads(raw_ack), demo, context, now=int(time.time()))['schema_version'], '1.0.0')
        self.assertEqual(_history(self.contest), [])

    def test_http_interleaves_versions_and_replays_saved_receipt_after_loss(self):
        demo = _demo(self.contest, self.sequence)
        payload = _reference_at(self.contest, 1)
        official = _envelope(payload, self.sequence + 1)
        later_demo = _demo(_id(), self.sequence + 2)
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, demo)[0], 200)
            rebound = {**official, 'message_id': demo['message_id']}
            self.assertEqual(_deliver(port, rebound)[0], 409)
            self.assertIsNone(_receipt(official['sequence']))
            raw = json.dumps(official, indent=2, ensure_ascii=False).encode()
            self.assertEqual(_deliver(port, official, raw=raw, lose_ack=True)[:2], (200, None))
            saved = _receipt(official['sequence'])
            self.assertEqual(_history(self.contest), [payload])
            self.assertEqual(_deliver(port, later_demo)[0], 200)
            status, raw_ack, received = _deliver(port, official)
            page = json.loads(_request(port, '/api/catalog?limit=100')[1])
        self.assertEqual(status, 200)
        self.assertEqual(raw_ack, canonical(saved))
        self.assertEqual(auth.verify_official_ack(raw_ack, received, official), saved)
        self.assertEqual((saved['schema_version'], saved['disposition']), ('2.0.0', 'applied'))
        for version, sequence in [('1.0.0', self.sequence), ('2.0.0', self.sequence + 1), ('1.0.0', self.sequence + 2)]:
            self.assertEqual(_receipt(sequence)['schema_version'], version)
        with self.assertRaises(ContractError):
            auth.verify_official_ack(raw_ack, received, {**official, 'sequence': official['sequence'] + 1})
        wrong_ack = canonical({**saved, 'schema_version': '1.0.0'})
        signed = auth.headers(wrong_ack, 'ack', path=auth.OFFICIAL_PATH, original=official)
        with self.assertRaises(ContractError):
            auth.verify_official_ack(wrong_ack, {key.lower(): value for key, value in signed.items()}, official)
        self.assertEqual(_lane()[0], later_demo['sequence'])
        self.assertEqual(_history(self.contest), [payload])
        self.assertEqual(payload['view']['tier'], 'historical_reference')
        self.assertIs(payload['view']['selection_eligible'], False)
        self.assertTrue(page['fixture_only'])
        item = next(item for item in page['items'] if item['id'] == self.contest)
        self.assertEqual(item['snapshot'], demo['payload'])

    def test_signed_wrong_path_version_or_original_leave_no_receipt(self):
        message = _envelope(_reference_at(self.contest, 1), self.sequence)
        raw = canonical(message)
        signed_v1 = auth.headers(raw, 'deliver')
        signed_v2 = auth.headers(raw, 'deliver', path=auth.OFFICIAL_PATH, original=message)
        other = _demo(self.contest, self.sequence)
        raw_v1 = canonical(other)
        wrong_version = canonical({**message, 'schema_version': '2.1.0'})
        wrong_original = {**message, 'message_id': _id()}
        with self.assertRaises(ContractError):
            auth.verify(raw, {key.lower(): value for key, value in signed_v1.items()}, 'deliver', message)
        with _running_api(self.directory, self.token, enable=True) as port:
            attempts = [
                (auth.OFFICIAL_PATH, raw, signed_v1, 409),
                (auth.PATH, raw, signed_v2, 409),
                (auth.PATH, raw_v1, auth.headers(raw_v1, 'deliver', path=auth.OFFICIAL_PATH, original=message), 409),
                (auth.OFFICIAL_PATH, raw_v1, auth.headers(raw_v1, 'deliver'), 409),
                (auth.OFFICIAL_PATH, wrong_version, auth.headers(wrong_version, 'deliver', path=auth.OFFICIAL_PATH, original=message), 409),
                (auth.OFFICIAL_PATH, raw, auth.headers(raw, 'deliver', path=auth.OFFICIAL_PATH, original=wrong_original), 409),
                ('/transfer/%76%32/catalog', raw, signed_v2, 404),
                (f'{auth.OFFICIAL_PATH}?unexpected=1', raw, signed_v2, 404),
            ]
            for path, body, signed, expected in attempts:
                with self.subTest(path=path, status=expected):
                    self.assertEqual(_request(port, path, raw=body, headers=signed)[0], expected)
                    self.assertEqual(_lane(), self.before)
                    self.assertIsNone(_receipt(self.sequence))
            self.assertEqual(_history(self.contest), [])
            self.assertEqual(_deliver(port, message)[0], 200)

    def test_authority_hold_and_2_0_historical_updates_preserve_scope_and_receipts(self):
        sibling = _reference_at(self.contest, 1)
        scope = {**sibling['effective_scope'], 'offering_id': _id()}
        reference = _reference_at(self.contest, 2, scope)
        held = _authority_hold(reference)
        rechecked = {**reference, 'revision': 4}
        target = self.sequence + 2
        message = _envelope(held, target, '2.1.0')
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, _envelope(sibling, self.sequence))[0], 200)
            self.assertEqual(_deliver(port, _envelope(reference, self.sequence + 1))[0], 200)
            before = _lane()
            with connect('vps') as connection, self.assertRaisesRegex(RuntimeError, 'Injected precommit failure'):
                receive_official(connection, message, fail_before_commit=True)
            self.assertEqual(_lane(), before)
            self.assertIsNone(_receipt(target))
            self.assertEqual(_projected(self.contest)[scope['offering_id']], (scope['act_id'], 2, None))
            self.assertEqual(_deliver(port, message, lose_ack=True)[:2], (200, None))
            saved = _receipt(target)
            self.assertEqual((saved['schema_version'], saved['disposition']), ('2.1.0', 'applied'))
            self.assertEqual(_projected(self.contest)[scope['offering_id']], (scope['act_id'], 2, 3))
            stale_reference = _envelope(reference, target + 1)
            self.assertEqual(_deliver(port, stale_reference)[0], 200)
            self.assertEqual(_receipt(target + 1)['disposition'], 'stale')
            self.assertEqual(_deliver(port, _envelope(rechecked, target + 2))[0], 200)
            status, raw_ack, received = _deliver(port, message)
            self.assertEqual((status, raw_ack), (200, canonical(saved)))
            self.assertEqual(auth.verify_official_ack(raw_ack, received, message), saved)
            stale_hold = _envelope(held, target + 3, '2.1.0')
            self.assertEqual(_deliver(port, stale_hold)[0], 200)
            self.assertEqual((_receipt(target + 3)['schema_version'], _receipt(target + 3)['disposition']),
                             ('2.1.0', 'stale'))
        sibling_scope = sibling['effective_scope']
        self.assertEqual(_projected(self.contest), {sibling_scope['offering_id']: (sibling_scope['act_id'], 1, None),
                                                   scope['offering_id']: (scope['act_id'], 4, 3)})
        self.assertEqual(_history(self.contest), [sibling, reference, held, rechecked])

    def test_authority_hold_requires_exact_prior_key_digest_source_and_citation(self):
        sibling = _reference_at(self.contest, 1)
        reference = _reference_at(self.contest, 2)
        held = _authority_hold(reference)
        target = self.sequence + 2
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, _envelope(sibling, self.sequence))[0], 200)
            self.assertEqual(_deliver(port, _envelope(reference, self.sequence + 1))[0], 200)
            before = _lane(), _projected(self.contest), _history(self.contest)
            changes = (
                {'effective_scope': sibling['effective_scope']},
                {'cause': {**held['cause'], 'reference_payload_digest': 'f' * 64}},
                {'source': {**held['source'], 'receipt_binding': 'e' * 64}},
                {'source_checked_at': '2026-11-18T00:00:00.000000Z'},
                {'proof': {**held['proof'], 'start': held['proof']['start'] + 1}},
                {'cause': {**held['cause'], 'kind': 'route_replaced'}},
            )
            for values in changes:
                with self.subTest(keys=values.keys()):
                    invalid = _envelope({**held, **values}, target, '2.1.0')
                    self.assertEqual(_deliver(port, invalid)[0], 409)
                    self.assertIsNone(_receipt(target))
                    self.assertEqual((_lane(), _projected(self.contest), _history(self.contest)), before)
            self.assertEqual(_deliver(port, _envelope(held, target, '2.1.0'))[0], 200)
            before = _lane(), _projected(self.contest), _history(self.contest)
            prior_withdrawal = {**held, 'revision': 4, 'cause': {**held['cause'], 'reference_revision': 3,
                                                                'reference_payload_digest': digest(held)}}
            self.assertEqual(_deliver(port, _envelope(prior_withdrawal, target + 1, '2.1.0'))[0], 409)
            self.assertIsNone(_receipt(target + 1))
            self.assertEqual((_lane(), _projected(self.contest), _history(self.contest)), before)

    def test_authority_hold_requires_its_version_signature_and_exact_v2_path(self):
        reference = _reference_at(self.contest, 1)
        prior = _envelope(reference, self.sequence)
        message = _envelope(_authority_hold(reference, 'route_revoked'), self.sequence + 1, '2.1.0')
        raw = canonical(message)
        signed = auth.headers(raw, 'deliver', path=auth.OFFICIAL_PATH, original=message)
        clock = (int(signed['X-Transfer-Issued']), int(signed['X-Transfer-Expires']), int(signed['X-Transfer-Epoch']))
        binding = auth.assertion(raw, 'deliver', *clock, path=auth.OFFICIAL_PATH, original=message)
        _, key = auth.credential()
        old_signature = hmac.new(key, binding.replace(b'\n2.1.0\n', b'\n2.0.0\n'), sha256).hexdigest()
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, prior)[0], 200)
            before = _lane()
            wrong_version = {**signed, 'X-Transfer-Signature': old_signature}
            for path, headers, expected in ((auth.OFFICIAL_PATH, wrong_version, 409),
                                            (auth.PATH, signed, 409), ('/transfer/%76%32/catalog', signed, 404)):
                self.assertEqual(_request(port, path, raw=raw, headers=headers)[0], expected)
                self.assertEqual(_lane(), before)
                self.assertIsNone(_receipt(message['sequence']))
            self.assertEqual(_deliver(port, message)[0], 200)

    def test_scoped_withdrawal_preserves_siblings_and_survives_new_historical_references(self):
        first = _reference_at(self.contest, 1)
        sibling = _reference_at(self.contest, 2)
        other = _reference_at(_id(), 1)
        first_scope, sibling_scope = first['effective_scope'], sibling['effective_scope']
        offering, first_act = first_scope['offering_id'], first_scope['act_id']
        sibling_id, sibling_act = sibling_scope['offering_id'], sibling_scope['act_id']
        other_scope = other['effective_scope']
        demo = _demo(self.contest, self.sequence)
        withdrawal = _withdrawal(self.contest, 3, first_scope)
        contest_scope = {'kind': 'contest', 'act_id': sibling_act}
        contest_withdrawal = _withdrawal(self.contest, 5, contest_scope)
        newer = {**first, 'revision': 4}
        discovered_later = _reference_at(self.contest, 6)
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, demo)[0], 200)
            for value in (first, sibling, other):
                self.assertEqual(_deliver(port, _envelope(value, _lane()[0] + 1))[0], 200)
            target_seq = _lane()[0] + 1
            wrong_act = {**first_scope, 'act_id': sibling_act}
            for invalid in (_withdrawal(self.contest, 3, wrong_act),
                            _withdrawal(self.contest, 3, {'kind': 'contest', 'act_id': other_scope['act_id']}),
                            _reference_at(self.contest, 3, wrong_act),
                            _reference_at(_id(), 1, first_scope)):
                self.assertEqual(_deliver(port, _envelope(invalid, target_seq))[0], 409)
                self.assertIsNone(_receipt(target_seq))
            self.assertEqual(_history(self.contest), [first, sibling])
            message = _envelope(withdrawal, target_seq)
            withdrawal_ack = _deliver(port, message)
            self.assertEqual(withdrawal_ack[0], 200)
            self.assertEqual(_deliver(port, message)[1], withdrawal_ack[1])
            stale = _envelope(first, target_seq + 1)
            self.assertEqual(_deliver(port, stale)[0], 200)
            self.assertEqual(_receipt(stale['sequence'])['disposition'], 'stale')
            conflict = _envelope({**withdrawal, 'reason': 'source_withdrawn'}, target_seq + 2)
            self.assertEqual(_deliver(port, conflict)[0], 409)
            self.assertIsNone(_receipt(conflict['sequence']))
            self.assertEqual(_deliver(port, _envelope(newer, target_seq + 2))[0], 200)
            self.assertEqual(_projected(self.contest), {offering: (first_act, 4, 3), sibling_id: (sibling_act, 2, None)})
            self.assertEqual(_deliver(port, _envelope(contest_withdrawal, target_seq + 3))[0], 200)
            self.assertEqual(_deliver(port, _envelope(discovered_later, target_seq + 4))[0], 200)
            stale_sibling = _envelope(sibling, target_seq + 5)
            self.assertEqual(_deliver(port, stale_sibling)[0], 200)
            self.assertEqual(_receipt(stale_sibling['sequence'])['disposition'], 'stale')
        new_scope = discovered_later['effective_scope']
        self.assertEqual(_projected(self.contest), {offering: (first_act, 4, 5), sibling_id: (sibling_act, 2, 5),
                         new_scope['offering_id']: (new_scope['act_id'], 6, 5)})
        self.assertEqual(_projected(other['contest_id']), {other_scope['offering_id']: (other_scope['act_id'], 1, None)})
        self.assertEqual(_history(self.contest), [first, sibling, withdrawal, newer, contest_withdrawal, discovered_later])
        self.assertEqual(_rows('SELECT payload FROM dentro_app_catalog_projection WHERE contest_id=%s', self.contest),
                         [(demo['payload'],)])

    def test_unsupported_identity_corrections_leave_no_receipt_or_cursor_advance(self):
        reference = _reference_at(self.contest, 1)
        first = _envelope(reference, self.sequence)
        scope = {'kind': 'contest', 'act_id': reference['effective_scope']['act_id']}
        correction = {**_withdrawal(self.contest, 2, scope), 'variant': 'identity_correction'}
        del correction['reason']
        changes = [{'kind': 'alias', 'canonical_contest_id': _id()},
                   {'kind': 'merge', 'surviving_contest_id': _id()},
                   {'kind': 'split', 'successor_contest_ids': [_id(), _id()]}]
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, first)[0], 200)
            before = _lane()
            for change in changes:
                message = _envelope({**correction, 'change': change}, self.sequence + 1)
                validate_official_envelope(message)
                self.assertEqual(_deliver(port, message)[0], 409)
                self.assertEqual(_lane(), before)
                self.assertIsNone(_receipt(message['sequence']))
        self.assertEqual(_history(self.contest), [reference])

    def test_opening_act_accepts_sibling_offerings_and_rejects_another_contest(self):
        first = _reference_at(self.contest, 1)
        first_scope = first['effective_scope']
        act = first_scope['act_id']
        sibling_scope = {**first_scope, 'offering_id': _id()}
        sibling = _reference_at(self.contest, 2, sibling_scope)
        second_contest = _id()
        conflicting = _reference_at(second_contest, 1, {**first_scope, 'offering_id': _id()})
        independent = _reference_at(second_contest, 1)
        target_sequence = self.sequence + 2
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, _envelope(first, self.sequence))[0], 200)
            self.assertEqual(_deliver(port, _envelope(sibling, self.sequence + 1))[0], 200)
            before = _lane()
            self.assertEqual(_deliver(port, _envelope(conflicting, target_sequence))[0], 409)
            self.assertEqual(_lane(), before)
            self.assertIsNone(_receipt(target_sequence))
            self.assertEqual(_history(second_contest), [])
            self.assertEqual(_projected(second_contest), {})
            self.assertEqual(_deliver(port, _envelope(independent, target_sequence))[0], 200)
        self.assertEqual(_projected(self.contest), {first_scope['offering_id']: (act, 1, None),
                         sibling_scope['offering_id']: (act, 2, None)})
        with connect('vps') as connection, self.assertRaises(ForeignKeyViolation), connection.transaction():
            connection.execute('UPDATE dentro_app_official_catalog_projection SET act_id=%s WHERE contest_id=%s',
                               (act, second_contest))

    def test_sequence_and_revision_gaps_hold_until_reconciliation(self):
        first = _reference_at(self.contest, 1)
        official = _envelope(first, self.sequence + 1)
        with _running_api(self.directory, self.token, enable=True) as port:
            self.assertEqual(_deliver(port, official)[0], 409)
            self.assertEqual(_lane(), (self.before[0], official['sequence']))
            self.assertIsNone(_receipt(official['sequence']))
            self.assertEqual(_history(self.contest), [])
            self.assertEqual(_deliver(port, _demo(_id(), self.sequence))[0], 200)
            self.assertEqual(_deliver(port, official)[0], 200)
            self.assertEqual(_lane(), (official['sequence'], official['sequence']))
            incorrect_next = _envelope({**first, 'revision': 3}, official['sequence'] + 1)
            self.assertEqual(_deliver(port, incorrect_next)[0], 409)
            self.assertEqual(_lane(), (official['sequence'], incorrect_next['sequence']))
            self.assertIsNone(_receipt(incorrect_next['sequence']))
            self.assertEqual(_history(self.contest), [first])
            next_payload = {**first, 'revision': 2}
            self.assertEqual(_deliver(port, _envelope(next_payload, incorrect_next['sequence']))[0], 200)
        self.assertEqual(_lane(), (incorrect_next['sequence'], incorrect_next['sequence']))
        self.assertEqual(_history(self.contest), [first, next_payload])

    def test_precommit_error_rolls_back_history_projection_receipt_and_cursor(self):
        payload = _reference_at(self.contest, 1)
        message = _envelope(payload, self.sequence)
        with connect('vps') as connection:
            with self.assertRaisesRegex(RuntimeError, 'Injected precommit failure'):
                receive_official(connection, message, fail_before_commit=True)
        self.assertEqual(_history(self.contest), [])
        self.assertEqual(_projected(self.contest), {})
        self.assertIsNone(_receipt(self.sequence))
        self.assertEqual(_lane(), self.before)
        with connect('vps') as connection:
            ack = receive_official(connection, message)
        self.assertEqual(ack, _receipt(self.sequence))
        self.assertEqual(_history(self.contest), [payload])
        self.assertEqual(_lane()[0], self.sequence)

    def test_delivery_uses_the_transaction_lock_for_the_exact_contest(self):
        message = _envelope(_reference_at(self.contest, 1), self.sequence)
        with connect('vps') as holder, connect('vps') as contender:
            with self.assertRaisesRegex(ValueError, 'requires an open transaction'):
                lock_official_contest(holder, self.contest)
            contender.execute("SET lock_timeout='100ms'")
            contender.commit()
            with holder.transaction():
                lock_official_contest(holder, self.contest)
                with contender.transaction():
                    lock_official_contest(contender, _id())
                with self.assertRaises(LockNotAvailable):
                    receive_official(contender, message)
                self.assertEqual(_lane(), self.before)
                self.assertIsNone(_receipt(self.sequence))
            self.assertEqual(receive_official(contender, message)['disposition'], 'applied')
