"""Exercise search provenance and the independent route verifier."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.listings.deepseek_scout import credential_matches, go_options, go_provider, scout, search_results, verify
from rebuild.listings.range_http import Response

ROOT='https://issuer.example.gov.br/concursos'
CANDIDATE='https://issuer.example.gov.br/editais'


class DeepSeekScoutTests(TestCase):
    def test_model_cannot_invent_candidates_or_choose_a_nonofficial_result(self):
        def provider(key,path,payload):
            if path.endswith('/search'):
                return {'results':[{'url':'https://aggregator.example.org/editais'},{'url':CANDIDATE}]}
            options=json.loads(payload['messages'][-1]['content'])['options']
            self.assertEqual([item['url'] for item in options],[CANDIDATE])
            return {'choices':[{'message':{'content':json.dumps({'index':index})}}]}

        for index, expected in ((0,CANDIDATE),(1,None),(True,None)):
            self.assertEqual(scout('fixture',ROOT,'orgao',provider),expected)

    def test_verifier_requires_a_first_party_referral_and_retains_originals(self):
        with TemporaryDirectory() as path:
            work=Path(path)
            bodies={ROOT:b'<a href="/editais">Editais</a>',CANDIDATE:b'<p>Official archive</p>'}

            def fetch(url, deadline):
                return Response(url,bodies[url],200,{})

            receipt=verify(ROOT,CANDIDATE,work,fetch)
            self.assertEqual(receipt['status'],'evidence_ready')
            self.assertEqual((work/receipt['candidate_sha256']).read_bytes(),bodies[CANDIDATE])
            bodies[ROOT]=b'<a href="/other">Other archive</a>'
            self.assertEqual(verify(ROOT,CANDIDATE,work,fetch)['status'],'held')

    def test_go_candidates_match_requested_route_kind(self):
        html = b'<a href="/editais">Concursos recentes</a><a href="/banca">Banca organizadora</a>'

        def fetch(url, deadline):
            return Response(url, html, 200, {})

        self.assertEqual([item['url'] for item in go_options(ROOT, 'banca', fetch)],
                         ['https://issuer.example.gov.br/banca'])
        self.assertEqual([item['url'] for item in go_options(ROOT, 'orgao', fetch)],
                         [CANDIDATE])
        self.assertEqual(go_options(ROOT, 'diario', fetch), [])

    def test_credentials_are_provider_specific(self):
        self.assertTrue(credential_matches('oc_sk_fixture_123', 'opencode-go'))
        self.assertFalse(credential_matches('oc_sk_fixture_123', 'deepseek'))
        self.assertFalse(credential_matches('sk-fixture-123', 'opencode-go'))
        self.assertTrue(credential_matches('sk-fixture-123', 'deepseek'))

    def test_public_search_runs_only_if_local_candidates_are_missing(self):
        def search(reference, kind):
            calls.append((reference, kind))
            return expected

        expected = [{'url': CANDIDATE}]
        calls = []
        for local in (expected, []):
            provider = go_provider(ROOT, 'banca', lambda *_: local, search)
            self.assertEqual(provider('fixture', '/v1/tools/search', {}), {'results': expected})
        self.assertEqual(calls, [(ROOT, 'banca')])

    def test_public_search_decodes_mcp_response(self):
        rows = {'results': [{'url': CANDIDATE, 'snippet': 'Official'}]}
        body = json.dumps({'id': 1, 'result': {'content': [{'text': json.dumps(rows)}]}}).encode()
        for raw in (body, b'event: message\ndata: ' + body + b'\n\n'):
            self.assertEqual(search_results(raw)[0]['summary'], 'Official')

    def test_generic_referral_cannot_verify_banca(self):
        def fetch(url, deadline):
            self.assertEqual(url, ROOT)
            return Response(url, b'<a href="/editais">Concursos recentes</a>', 200, {})

        self.assertEqual(verify(ROOT, CANDIDATE, Path('.'), fetch, kind='banca')['status'],
                         'held')

    def test_external_banca_requires_explicit_official_referral(self):
        organizer = 'https://organizer.example.org/event'
        root_body = b'<a href="https://organizer.example.org/event">Banca organizadora</a>'

        def fetch(url, deadline):
            return Response(url, root_body if url == ROOT else b'Event', 200, {})

        with TemporaryDirectory() as path:
            self.assertEqual(verify(ROOT, organizer, Path(path), fetch, kind='banca')['status'],
                             'evidence_ready')
