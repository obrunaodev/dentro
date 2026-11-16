"""Exact official JS/API/PDF proof and isolated persistence failure regressions."""
from copy import deepcopy
import json
import logging
from pathlib import Path
import sys
import unittest
from uuid import uuid4
import psycopg
from rebuild.events.proof import acquire, assess, native
from rebuild.events.runner import retained
from rebuild.events.script_attachment import concatenate, qualify
from rebuild.events.store import record, report
from rebuild.institutions.source import canonical, digest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.sync import connect

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / 'rebuild/events/trf6_javascript_policy.json').read_text())
CAPTURES, _ = retained(ROOT / 'docs/verification/dentro-rebuild/evidence/c41-event-route', POLICY)
TEXTS = {'banca-opening': native(CAPTURES['banca-opening']['raw'], 'pdf', [1])[0]}
logging.getLogger('pypdf').setLevel(logging.ERROR)


def changed(captures, key, raw):
    """Replace simulated I/O bytes and their matching transport digest together."""
    captures[key].update(raw=raw, sha256=digest(raw))


class ScriptProofTests(unittest.TestCase):
    def test_official_js_only_path_derives_one_native_attachment(self):
        result = assess(POLICY, CAPTURES)
        self.assertEqual(result['state'], 'qualified')
        proof = result['javascript_attachment']
        self.assertEqual((proof['initial_html_anchor_count'], proof['qualified_attachment_count']), (0, 1))
        self.assertEqual(proof['listed_attachment_count'], 24)
        self.assertEqual(proof['event_parameter'], 'trf6_24')
        self.assertEqual(proof['attachment']['sha256'], '1cd8d694cd99fcb5099033d4440127dc482c5669927dd2c7e70ea839291fcecc')
        self.assertEqual(proof['attachment']['url'], POLICY['documents']['banca-opening']['url'])
        self.assertEqual(proof['api_url'], POLICY['documents']['banca-api']['url'])
        self.assertEqual(proof['method'], 'bounded_script_public_api')
        self.assertFalse(proof['javascript_executed'])
        self.assertFalse(proof['browser_rendered'])
        self.assertFalse(result['active_admission'])

    def test_concat_supports_only_literal_strings_and_bound_operands(self):
        self.assertEqual(concatenate('"x.concat(y)".concat(value,"/)")', {'value': 'z'}), 'x.concat(y)z/)')
        for expression in ('window.fetch("https://example.org")', 'a.concat(b)', '""+value', '"".concat(unknown)', '"".concat(value.toLowerCase())'):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                concatenate(expression, {'value': 'event'})

    def test_changed_script_or_disconnected_decoy_is_not_supported(self):
        original = CAPTURES['banca-script']['raw']
        old = b'itens:e.arquivosEdital,identificador:this.props.match.params.identificador'
        for raw in (original.replace(b'https://apis.cebraspe.org.br/cebraspe/eventos', b'https://foreign.example.org/api'),
                    original.replace(old, b'itens:e.arquivosGabarito,identificador:this.props.match.params.identificador') + old):
            captures = deepcopy(CAPTURES)
            changed(captures, 'banca-script', raw)
            with self.assertRaisesRegex(ValueError, 'reviewed control flow'):
                qualify(POLICY, captures, TEXTS)

    def test_html_script_change_or_direct_attachment_is_rejected(self):
        for raw in (CAPTURES['banca-event']['raw'].replace(b'main.ec8dbc70.chunk.js', b'main.other.chunk.js'),
                    CAPTURES['banca-event']['raw'] + b'<a href="file.pdf">file</a>',
                    b'<script type="application/json" src="/concursos/static/js/main.ec8dbc70.chunk.js"></script>',
                    b'<template><script src="/concursos/static/js/main.ec8dbc70.chunk.js"></script></template>'):
            captures = deepcopy(CAPTURES)
            changed(captures, 'banca-event', raw)
            with self.assertRaises(ValueError):
                qualify(POLICY, captures, TEXTS)

    def test_recipe_endpoint_mismatch_is_not_repaired_from_policy(self):
        for key in ('banca-api', 'banca-opening'):
            policy = deepcopy(POLICY)
            policy['documents'][key]['url'] += '.other'
            with self.assertRaisesRegex(ValueError, 'differs from acquired endpoint'):
                qualify(policy, CAPTURES, TEXTS)

    def test_wrong_event_and_unsupported_file_branches_are_rejected(self):
        for field, value in [('eventoURL', 'OTHER_EVENT'), ('eventoTipo', 'vestibulares')]:
            captures = deepcopy(CAPTURES)
            document = json.loads(captures['banca-api']['raw'])
            document[field] = value
            changed(captures, 'banca-api', canonical(document))
            with self.assertRaises(ValueError):
                qualify(POLICY, captures, TEXTS)
        for field, value in [('isGuid', True), ('isGuid', 0), ('tipoExtensaoArquivo', '_explorer')]:
            captures = deepcopy(CAPTURES)
            document = json.loads(captures['banca-api']['raw'])
            entry = next(item for item in document['arquivosEdital'] if item['nomeArquivo'] == POLICY['javascript_attachment']['filename'])
            entry[field] = value
            changed(captures, 'banca-api', canonical(document))
            with self.assertRaisesRegex(ValueError, 'unsupported script branch'):
                qualify(POLICY, captures, TEXTS)

    def test_unlisted_or_ambiguous_attachment_cannot_be_qualified(self):
        for mode in ('missing', 'duplicate'):
            captures = deepcopy(CAPTURES)
            document = json.loads(captures['banca-api']['raw'])
            entry = next(item for item in document['arquivosEdital'] if item['nomeArquivo'] == POLICY['javascript_attachment']['filename'])
            if mode == 'missing':
                entry['nomeArquivo'] = 'same_host_wrong_event.pdf'
            else:
                document['arquivosEdital'].append(entry)
            changed(captures, 'banca-api', canonical(document))
            with self.assertRaisesRegex(ValueError, 'absent or ambiguous'):
                qualify(POLICY, captures, TEXTS)

    def test_native_wrong_issuer_event_and_act_remain_unqualified(self):
        for old, new in [('6ª REGIÃO', '5ª REGIÃO'), ('1º CONCURSO', '2º CONCURSO'), ('10 DE OUTUBRO DE 2024', '11 DE OUTUBRO DE 2024')]:
            texts = {'banca-opening': TEXTS['banca-opening'].replace(old, new)}
            self.assertNotEqual(texts, TEXTS)
            with self.assertRaisesRegex(ValueError, 'Native script attachment identity differs'):
                qualify(POLICY, CAPTURES, texts)

    def test_failed_api_or_attachment_acquisition_keeps_explicit_gap(self):
        for missing in ('banca-api', 'banca-opening'):
            def source(url, allowed, deadline):
                key = next(key for key, spec in POLICY['documents'].items() if spec['url'] == url)
                if key == missing:
                    raise OSError('simulated official source outage')
                return CAPTURES[key]
            captures, failures = acquire(POLICY, fetcher=source)
            result = assess(POLICY, captures, failures)
            self.assertEqual(result['state'], 'unresolved')
            self.assertNotIn('javascript_attachment', result)
            self.assertTrue(any(gap['source'] == missing and gap['reason'] == 'source_unavailable' for gap in result['gaps']))

    def test_foreign_or_same_host_wrong_event_attachment_origin_rejected(self):
        for url in ('https://foreign.example.org/file.pdf', POLICY['documents']['banca-opening']['url'].replace('/trf6_24/', '/other_event/')):
            captures = deepcopy(CAPTURES)
            captures['banca-opening']['url'] = url
            with self.assertRaisesRegex(ValueError, 'Source origin differs'):
                assess(POLICY, captures)


class LateScriptFailure(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        cursor = super().execute(query, *args, **kwargs)
        if (str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_event_route_source')
                and args[0][1] == 'banca-opening'):
            raise ConnectionError('simulated late SQL failure after JS attachment origin insert')
        return cursor


class ScriptDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.policy = deepcopy(POLICY)
        self.policy['route_key'] = 'c42-test-' + uuid4().hex

    def tearDown(self):
        with self.connection.transaction():
            self.connection.execute('''DELETE FROM public.dentro_iaia_event_route_source WHERE check_id IN
                (SELECT check_id FROM public.dentro_iaia_event_route_check WHERE route_key=%s)''', (self.policy['route_key'],))
            self.connection.execute('DELETE FROM public.dentro_iaia_event_route_check WHERE route_key=%s', (self.policy['route_key'],))
        self.connection.close()

    def test_replay_preserves_origins_and_does_not_hide_later_failure(self):
        first = record(self.connection, self.policy, CAPTURES)
        second = record(self.connection, self.policy, CAPTURES)
        self.assertEqual(first['check_id'], second['check_id'])
        count = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_event_route_source WHERE check_id=%s', (first['check_id'],)).fetchone()[0]
        self.assertEqual(count, 9)
        missing = dict(CAPTURES)
        del missing['banca-opening']
        failure = record(self.connection, self.policy, missing)
        self.assertEqual(failure['state'], 'unresolved')
        self.assertEqual(record(self.connection, self.policy, CAPTURES)['check_id'], first['check_id'])
        latest = report(self.connection, self.policy)
        self.assertEqual((latest['check_id'], latest['state']), (failure['check_id'], 'unresolved'))
        self.assertNotIn('javascript_attachment', latest)
        self.assertEqual(len(latest['history']), 1)

    def test_late_failure_rolls_back_js_check_origins_and_new_body(self):
        captures = deepcopy(CAPTURES)
        changed(captures, 'institution-index', captures['institution-index']['raw'] + uuid4().hex.encode())
        before = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_institution_document').fetchone()[0]
        with LateScriptFailure.connect(self.connection.info.dsn, password=self.connection.info.password, autocommit=True) as failed:
            with self.assertRaises(ConnectionError):
                record(failed, self.policy, captures)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_event_route_check WHERE route_key=%s', (self.policy['route_key'],)).fetchone()[0], 0)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_institution_document').fetchone()[0], before)

    def test_unverified_attachment_origin_never_writes(self):
        captures = deepcopy(CAPTURES)
        captures['banca-opening']['url'] = 'https://foreign.example.org/file.pdf'
        with self.assertRaises(ValueError):
            record(self.connection, self.policy, captures)
        self.assertEqual(report(self.connection, self.policy)['state'], 'unqualified')


if __name__ == '__main__':
    unittest.main()
