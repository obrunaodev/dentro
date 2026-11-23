"""Exercise search provenance and the independent route verifier."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.listings.deepseek_scout import credential_matches, go_options, scout, verify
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
