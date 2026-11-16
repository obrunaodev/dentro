import hashlib
import json
from pathlib import Path
import unittest
from urllib.request import Request

from publisher import fetch_dom_issue, load_municipal_artifacts
from run import default_policy_for


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / 'rebuild/publishers/municipal_policy.json'
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
ACCESS_GAP = ROOT / 'rebuild/publishers/municipal_access_gap.json'


class MunicipalPublisherEvidenceTests(unittest.TestCase):
    @staticmethod
    def dom_fixture_opener(request, timeout):
        url = request.full_url
        if url.endswith('data=2026-11-10'):
            body = (EVIDENCE / 'edition-7803-date-lookup.json').read_bytes()
        elif url.endswith('/edicoes/7803/sumario'):
            body = (EVIDENCE / 'edition-7803-summary.json').read_bytes()
        elif '/documentos/6000f51e' in url:
            body = (EVIDENCE / 'edition-7803.pdf').read_bytes()
        elif url.endswith('data=2026-11-13'):
            body = (EVIDENCE / 'edition-7807-date-lookup.json').read_bytes()
        elif url.endswith('/edicoes/7807/sumario'):
            body = (EVIDENCE / 'edition-7807-summary.json').read_bytes()
        elif '/documentos/f817736f' in url:
            body = (EVIDENCE / 'edition-7807.pdf').read_bytes()
        else:
            raise AssertionError(f'Unexpected official DOM request: {url}')
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return None
            def read(self, limit): return body[:limit]
        return Response()

    def test_official_public_lookup_matches_unique_cmbh_page(self):
        issue = fetch_dom_issue('2026-11-10',493974,
            'AVISO DE LICITAÇÃO - PREGÃO ELETRÔNICO Nº 35/2026',
            'Câmara Municipal de Belo Horizonte',opener=self.dom_fixture_opener)
        self.assertEqual(issue['edition']['id'],7803)
        self.assertEqual(issue['page'],55)
        self.assertEqual(issue['edition_pdf_digest'],'9d50248998a2d895124c1d6c7e0fc17207c6939b94dd15208e03ae5b3b93566d')
        self.assertIn('PREGÃO ELETRÔNICO Nº 35/2026',issue['page_text'])

    def test_official_public_lookup_matches_smfa_act_page(self):
        issue = fetch_dom_issue('2026-11-13',494237,
            'CONCURSO PÚBLICO - EDITAL SMFA Nº 05/2023 - PRORROGAÇÃO DO PRAZO DE VALIDADE',
            'Secretaria Municipal de Fazenda',opener=self.dom_fixture_opener)
        self.assertEqual(issue['edition']['id'],7807)
        self.assertEqual(issue['page'],11)
        self.assertEqual(issue['edition_pdf_digest'],'560e5265f795af5c8107841b1ebd507049540f4762b7f11d2c51ad7aada39632')
        self.assertIn('12 DE NOVEMBRO DE 2026',issue['page_text'].upper())

    def test_runner_selects_policy_for_requested_reader(self):
        self.assertEqual(default_policy_for(True), POLICY)
        self.assertEqual(default_policy_for(False), ROOT / 'rebuild/publishers/tribunal_policy.json')

    def test_official_records_bind_act_issuer_and_exact_publication_date(self):
        policy, records = load_municipal_artifacts(POLICY)
        self.assertEqual(len(records), 2)
        self.assertEqual(policy['reader_status']['state'], 'act_records_verified_page_reader_unqualified')
        self.assertEqual({record[2]['orgao']['poder'] for record in records}, {'E', 'L'})
        executive, legislative = policy['publisher']['observed_institutions']
        self.assertIn('C1.3 bh-structure', executive['directory_anchor_status'])
        self.assertIn('distinct identity', executive['directory_anchor_status'])
        self.assertIn('not a member of the BH executive directory', legislative['directory_anchor_status'])
        self.assertEqual(executive['directory_membership']['native_id'], 'https://prefeitura.pbh.gov.br/fazenda')
        self.assertEqual(executive['directory_membership']['families'], ['executive_unit'])
        self.assertIsNone(legislative['directory_membership'])
        self.assertIn('https://prefeitura.pbh.gov.br/fazenda', policy['publisher']['authority_sources'])
        self.assertIn('https://www.cmbh.mg.gov.br/', policy['publisher']['authority_sources'])

    def test_two_distinct_issuers_share_dom_but_reader_is_not_overstated(self):
        policy = json.loads(POLICY.read_text())
        publisher = policy['publisher']
        self.assertEqual(publisher['publisher_key'], 'diario-oficial-de-belo-horizonte')
        self.assertEqual(publisher['observed_from'], '2026-11-10')
        self.assertEqual(publisher['observed_until'], '2026-11-13')
        self.assertEqual(policy['reader_status']['state'], 'act_records_verified_page_reader_unqualified')
        issuers = []
        for item in publisher['observed_institutions']:
            aid = item['acts'][0]
            raw = (EVIDENCE / f'act-{aid}.json').read_bytes()
            body = json.loads(raw)['data']
            issuers.append(body['orgao']['nome_orgao'])
            self.assertEqual(body['id'], int(aid))
            self.assertEqual(body['edicao_id'], item['edition_id'])
            self.assertEqual(body['documento_ato']['hash_arquivo'], hashlib.sha256(body['conteudo_html'].encode()).hexdigest())
            self.assertTrue(body['conteudo_html'].strip())
        self.assertEqual(issuers, ['Secretaria Municipal de Fazenda', 'Câmara Municipal de Belo Horizonte'])
        self.assertEqual(len({item['directory_native_id'] for item in publisher['observed_institutions']}), 2)

    def test_blocked_page_reader_is_machine_readable_and_bounded(self):
        policy = json.loads(POLICY.read_text())
        gap = json.loads(ACCESS_GAP.read_text())
        self.assertEqual(policy['reader_status']['state'], 'act_records_verified_page_reader_unqualified')
        self.assertEqual(gap['state'], 'public_issue_retrieval_available_act_record_protected')
        self.assertEqual(gap['checked_at'], '2026-11-16T21:51:10Z')
        self.assertEqual(gap['diagnosis']['official_homepage']['status'], 200)
        self.assertEqual(gap['diagnosis']['official_env_json']['status'], 200)
        self.assertEqual(gap['diagnosis']['official_api_act']['status'], 401)
        self.assertEqual(gap['diagnosis']['official_api_unauthed_routes']['edition_lookup_by_date_status'], 200)
        self.assertEqual(gap['diagnosis']['official_api_unauthed_routes']['document_download_status'], 200)
        self.assertIn('buscarpublicacaopordata', gap['diagnosis']['conclusion'])
        self.assertTrue(gap['initial_blocked_attempts'])
        self.assertTrue(all(attempt['status'] == 403 for attempt in gap['initial_blocked_attempts']))
        self.assertEqual(gap['retry_policy']['scheduler_implemented'], False)
        self.assertIn('metadata-derived PDF URLs', gap['retry_policy']['proposal'])
        self.assertIn('public edition summaries', gap['retry_policy']['proposal'])


if __name__ == '__main__':
    unittest.main()
