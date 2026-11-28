"""Official-byte replay plus synthetic I/O faults against isolated PostgreSQL."""
from copy import deepcopy
import json
import logging
from pathlib import Path
import sys
import time
import unittest
from uuid import uuid4
import psycopg
from rebuild.events.proof import acquire, assess
from rebuild.events.runner import retained
from rebuild.events.transport import fetch
from rebuild.events.store import record, report
from rebuild.institutions.source import PublicHTTPS
from rebuild.core.encoding import canonical, digest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.sync import connect

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / 'rebuild/events/trf6_policy.json').read_text())
CAPTURES, _ = retained(ROOT / 'docs/verification/dentro-rebuild/evidence/c41-event-route', POLICY)
logging.getLogger('pypdf').setLevel(logging.ERROR)


def synthetic():
    policy = deepcopy(POLICY)
    policy['route_key'] = 'c41-test-' + uuid4().hex
    common = 'TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO 1º CONCURSO PÚBLICO PARA A FORMAÇÃO DE CADASTRO DE RESERVA EDITAL Nº 14'
    policy['documents'] = {'diary': deepcopy(POLICY['documents']['diary'])}
    captures = {'diary': deepcopy(CAPTURES['diary'])}
    for key, url, body in [('institution', 'https://portal.trf6.jus.br/event', common + '<a href="https://banca.example.org/event">Concurso</a>'),
                           ('banca', 'https://banca.example.org/event', common)]:
        policy['documents'][key] = {'url': url, 'medium': 'html', 'required': []}
        raw = body.encode()
        captures[key] = {'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}],
                         'content_type': 'text/html', 'retrieved_at': '2026-11-16T22:00:00+00:00', 'sha256': digest(raw), 'raw': raw}
    policy['authority_roots'] = ['diary', 'institution']
    policy['edges'] = [{'from': 'institution', 'to': 'banca', 'kind': 'reference'}]
    policy['identity'] = {key: {'text': text, 'documents': list(captures)} for key, text in
                          [('issuer', 'TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO'),
                           ('event_scope', '1º CONCURSO PÚBLICO PARA A FORMAÇÃO DE CADASTRO DE RESERVA'), ('act', 'EDITAL Nº 14')]}
    return policy, captures


class ProofTests(unittest.TestCase):
    def test_official_primary_sources_and_explicit_limits(self):
        result = assess(POLICY, CAPTURES)
        self.assertEqual((result['state'], len(result['observations'])), ('qualified', 9))
        self.assertFalse(result['active_admission'])
        self.assertIn('date_conflict', result['act_correspondence'])
        self.assertTrue(any(edge['cross_domain'] for edge in result['edges']))

    def test_official_api_other_event_is_not_accepted(self):
        captures = deepcopy(CAPTURES)
        body = json.loads(captures['banca-api']['raw'])
        body['eventoURL'] = 'OTHER_EVENT'
        raw = canonical(body)
        captures['banca-api'].update(raw=raw, sha256=digest(raw))
        self.assertEqual(assess(POLICY, captures)['state'], 'unresolved')

    def test_wrong_event_or_issuer_keeps_gaps(self):
        for old, new in [('1º CONCURSO', '2º CONCURSO'), ('6ª REGIÃO', '5ª REGIÃO')]:
            policy, captures = synthetic()
            raw = captures['banca']['raw'].decode().replace(old, new).encode()
            captures['banca'].update(raw=raw, sha256=digest(raw))
            result = assess(policy, captures)
            self.assertEqual(result['state'], 'unresolved')
            self.assertTrue(result['gaps'])

    def test_failed_fetch_is_not_empty_or_qualified(self):
        policy, captures = synthetic()
        def source(url, allowed, deadline):
            if url == policy['documents']['banca']['url']:
                raise OSError('synthetic source outage')
            return next(item for item in captures.values() if item['url'] == url)
        actual, failures = acquire(policy, fetcher=source)
        result = assess(policy, actual, failures)
        self.assertEqual(result['state'], 'unresolved')
        self.assertNotIn('banca', result['observations'])

    def test_untrusted_origin_or_modified_bytes_rejected(self):
        for field, value in [('url', 'https://foreign.example.org/other'), ('sha256', '0' * 64)]:
            policy, captures = synthetic()
            captures['banca'][field] = value
            with self.assertRaises(ValueError):
                assess(policy, captures)

    def test_guarded_redirects_and_private_resolution(self):
        url, target = 'https://official.example.org/event', 'https://cdn.example.org/document'
        calls = []
        class Response:
            length = 0
            def __init__(self, host):
                self.status, self.host = (302 if host.startswith('official') else 200), host
                self.sent = False
            def getheader(self, name, default=None):
                return {'Location': target, 'Content-Type': 'text/html'}.get(name, default)
            def read1(self, count):
                if self.sent:
                    return b''
                self.sent = True
                return b'official body'
        class Connection:
            def __init__(self, host, timeout):
                self.host = host
                calls.append(host)
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response(self.host)
            def close(self): pass
        with self.assertRaises(ValueError):
            fetch(url, [url], time.monotonic() + 3, connection_factory=Connection)
        self.assertEqual(calls, ['official.example.org'])
        result = fetch(url, [url, target], time.monotonic() + 3, connection_factory=Connection)
        self.assertEqual(result['url'], target)
        from unittest.mock import patch
        import socket
        with patch('socket.getaddrinfo', return_value=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',443))]):
            with self.assertRaisesRegex(ValueError, 'Nonpublic'):
                PublicHTTPS('official.example.org').connect()


class LateFailure(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        cursor = super().execute(query, *args, **kwargs)
        if (str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_event_route_source')
                and args[0][1] == 'institution'):
            raise ConnectionError('synthetic late SQL failure after origin insert')
        return cursor


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.policy, self.captures = synthetic()

    def tearDown(self):
        with self.connection.transaction():
            self.connection.execute('''DELETE FROM public.dentro_iaia_event_route_source WHERE check_id IN
                (SELECT check_id FROM public.dentro_iaia_event_route_check WHERE route_key=%s)''', (self.policy['route_key'],))
            self.connection.execute('DELETE FROM public.dentro_iaia_event_route_check WHERE route_key=%s', (self.policy['route_key'],))
        self.connection.close()

    def test_replay_wrong_event_wrong_issuer_and_latest_failure(self):
        first = record(self.connection, self.policy, self.captures)
        self.assertEqual(first['state'], 'qualified')
        self.assertEqual(record(self.connection, self.policy, self.captures)['check_id'], first['check_id'])
        for old, new in [('1º CONCURSO', '2º CONCURSO'), ('6ª REGIÃO', '5ª REGIÃO')]:
            bad = deepcopy(self.captures)
            raw = bad['banca']['raw'].decode().replace(old, new).encode()
            bad['banca'].update(raw=raw, sha256=digest(raw))
            self.assertEqual(record(self.connection, self.policy, bad)['state'], 'unresolved')
        missing = dict(self.captures)
        del missing['banca']
        result = record(self.connection, self.policy, missing)
        self.assertEqual(report(self.connection, self.policy)['check_id'], result['check_id'])
        self.assertEqual(report(self.connection, self.policy)['state'], 'unresolved')
        self.assertEqual(len(report(self.connection, self.policy)['history']), 3)
        self.assertEqual(record(self.connection, self.policy, self.captures)['check_id'], first['check_id'])
        self.assertEqual(report(self.connection, self.policy)['state'], 'unresolved')

    def test_late_sql_failure_rolls_back_check_and_sources(self):
        raw = self.captures['institution']['raw'] + uuid4().hex.encode()
        self.captures['institution'].update(raw=raw, sha256=digest(raw))
        before = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_institution_document').fetchone()[0]
        dsn = self.connection.info.dsn
        with LateFailure.connect(dsn, password=self.connection.info.password, autocommit=True) as failed:
            with self.assertRaises(ConnectionError):
                record(failed, self.policy, self.captures)
        count = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_event_route_check WHERE route_key=%s',
                                        (self.policy['route_key'],)).fetchone()[0]
        self.assertEqual(count, 0)
        after = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_institution_document').fetchone()[0]
        self.assertEqual(before, after)

    def test_foreign_origin_cannot_write_a_check(self):
        self.captures['banca']['url'] = 'https://foreign.example.org/event'
        with self.assertRaises(ValueError):
            record(self.connection, self.policy, self.captures)
        self.assertEqual(report(self.connection, self.policy)['state'], 'unqualified')


if __name__ == '__main__':
    unittest.main()
