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
            self.assertIn(url, (ROOT, CANDIDATE))
            return Response(url, b'<a href="/editais">Concursos recentes</a>', 200, {})

        self.assertEqual(verify(ROOT, CANDIDATE, Path('.'), fetch, kind='banca')['status'],
                         'held')

    def test_banca_and_edital_must_share_the_same_official_record(self):
        organizer = 'https://organizer.example.org/event'
        other = 'https://organizer.example.org/other'
        notice = 'https://issuer.example.gov.br/concursos-recentes'
        edital = 'https://issuer.example.gov.br/edital-1'
        header = '<tr><th>Edital</th><th>Página da organizadora</th></tr>'
        row = f'<tr><td><a href="{edital}">Edital 1</a></td><td><a href="{organizer}">Banca</a></td></tr>'
        separate = f'<tr><td></td><td><a href="{other}">Banca</a></td></tr>'
        bodies = {
            ROOT: f'<a href="{notice}">Concursos recentes</a>'.encode(),
            notice: f'<table>{header}{row}{separate}</table>'.encode(),
            organizer: b'Organizer event',
        }

        def fetch(url, deadline):
            return Response(url, bodies.get(url, b''), 200 if url in bodies else 404, {})

        with TemporaryDirectory() as path:
            work = Path(path)
            receipt = verify(ROOT, organizer, work, fetch, kind='banca')
            self.assertEqual(receipt['status'], 'evidence_ready')
            self.assertEqual(receipt['edital_url'], edital)
            self.assertEqual([page['url'] for page in receipt['official_chain']], [ROOT, notice])
            self.assertEqual(verify(ROOT, other, work, fetch, kind='banca')['status'], 'held')
            bodies[notice] = f'<table>{header}{row.replace(organizer, "https://organizer.example.org/")}</table>'.encode()
            self.assertEqual(verify(ROOT, 'https://organizer.example.org/', work, fetch, kind='banca')['status'],
                             'held')

    def test_ambiguous_notice_does_not_bind_organizer(self):
        organizer = 'https://organizer.example.org/event'
        body = (f'<article><a href="/edital-1">Edital 1</a><a href="/edital-2">Edital 2</a>'
                f'<a href="{organizer}">Banca organizadora</a></article>').encode()

        def fetch(url, deadline):
            self.assertNotEqual(url, organizer)
            return Response(url, body if url == ROOT else b'', 200 if url == ROOT else 404, {})

        self.assertEqual(verify(ROOT, organizer, Path('.'), fetch, kind='banca')['status'], 'held')

    def test_blocked_event_requires_the_linked_official_edital_to_corroborate(self):
        organizer = 'https://organizer.example.org/event-1'
        edital = 'https://diario.example.gov.br/opening'
        body = (f'<article><a href="{edital}">Edital de abertura</a>'
                f'<a href="{organizer}">Banca organizadora</a></article>').encode()
        official = '<p>Inscrição <a href="https://organizer.example.org/">aqui</a></p>'.encode('latin-1')
        responses = {
            ROOT: Response(ROOT, body, 200, {}),
            organizer: Response(organizer, b'', 403, {}),
        }

        def fetch(url, deadline):
            return responses[url]

        with TemporaryDirectory() as temp:
            for source, status in ((official, 'evidence_ready'),
                                   (b'<a href="https://other.example.org/">Outra banca</a>', 'held')):
                responses[edital] = Response(edital, source, 200,
                                             {'content-type': 'text/html; charset=ISO-8859-1'})
                receipt = verify(ROOT, organizer, Path(temp), fetch, kind='banca')
                self.assertEqual(receipt['status'], status)
                if status == 'evidence_ready':
                    self.assertEqual(receipt['candidate_http_status'], 403)
                    self.assertEqual((Path(temp) / receipt['edital_sha256']).read_bytes(), official)
                    self.assertNotIn('candidate_sha256', receipt)

    def test_registry_link_is_a_lead_and_needs_own_edital(self):
        event = 'https://www.vunesp.com.br/SMGE2304'
        lookalike = 'https://www.vunesp.com.br.example.org/SMGE2304'

        def fetch(url, deadline):
            self.assertEqual(url, ROOT)
            return Response(ROOT, (f'<a href="{event}">Vunesp</a>'
                                   f'<a href="{lookalike}">Vunesp</a>').encode(), 200, {})

        self.assertEqual(go_options(ROOT, 'banca', fetch), [{'url': event, 'title': 'Vunesp'}])
        with TemporaryDirectory() as work:
            self.assertEqual(verify(ROOT, event, Path(work), fetch, kind='banca')['status'], 'held')

    def test_search_ranking_identifies_inventory_hosts_without_adding_urls(self):
        candidate = 'https://www.avalia.org.br/concursos/example'

        def provider(key, path, payload):
            if path.endswith('/search'):
                return {'results': [{'url': candidate}]}
            options = json.loads(payload['messages'][-1]['content'])['options']
            self.assertEqual([row['url'] for row in options], [candidate])
            self.assertEqual(options[0]['organizer_leads'], ['Instituto Avalia de Inovação em Avaliação e Seleção'])
            return {'choices': [{'message': {'content': '{"index": 0}'}}]}

        self.assertEqual(scout('fixture', ROOT, 'banca', provider), candidate)
