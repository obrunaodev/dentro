import hashlib
import json
from pathlib import Path
import unittest

from publisher import load_municipal_artifacts


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / 'rebuild/publishers/municipal_policy.json'
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'


class MunicipalPublisherEvidenceTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
