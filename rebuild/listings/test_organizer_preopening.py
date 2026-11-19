"""Verify official pre-opening organizer evidence and its authority boundaries."""

from dataclasses import replace
from datetime import date
import json
import unittest

from rebuild.listings.organizer_preopening import official_announcement, pncp_contract
from rebuild.listings.range_http import Response


class OrganizerPreopeningTests(unittest.TestCase):
    def test_institutional_selection_keeps_issuer_scope_and_original_date(self):
        root = 'https://www.gov.br/example'
        raw = ('<main><h1>Órgão seleciona Instituto Azul para organizar novo certame</h1>'
               '<span>Publicado em 15/06/2026</span><p>Instituto Azul é a banca organizadora '
               'do concurso público.</p></main>').encode()
        response = Response(root + '/noticias/selecao', raw, 200, {})
        scope = {'issuer_root': root, 'authorized_on': date(2026, 6, 1)}
        evidence = official_announcement(response, **scope)
        self.assertEqual((evidence['stage'], evidence['organizer'], evidence['published_on']),
                         ('organizer_selected', 'Instituto Azul', '2026-06-15'))
        self.assertIsNone(official_announcement(replace(response, url=root + '-other/news'), **scope))
        self.assertIsNone(official_announcement(replace(response, raw=raw.replace(b'Azul', b'Verde', 1)), **scope))

    def test_signed_contract_preserves_scope_and_rejects_wrong_issuer_or_old_date(self):
        cnpj = '12345678000100'
        contract = {'orgaoEntidade': {'cnpj': cnpj}, 'tipoContrato': {'id': 1},
                    'numeroControlePNCP': f'{cnpj}-2-000123/2026',
                    'nomeRazaoSocialFornecedor': 'Fundação Horizonte',
                    'objetoContrato': 'Organização e realização de concurso público para 70 cargos de Analista',
                    'dataAssinatura': '2026-06-11', 'dataPublicacaoPncp': '2026-06-15T14:10:00'}
        url = f'https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/contratos/2026/123'
        response = Response(url, json.dumps(contract).encode(), 200, {})
        scope = {'issuer_cnpj': cnpj, 'authorized_on': date(2026, 6, 1)}
        evidence = pncp_contract(response, **scope)
        self.assertEqual(evidence['stage'], 'contract_signed')
        self.assertIn('70 cargos de Analista', evidence['scope_as_printed'])
        self.assertIsNone(pncp_contract(response, **(scope | {'authorized_on': date(2026, 6, 12)})))
        self.assertIsNone(pncp_contract(replace(response, url=url.replace('/123', '/124')), **scope))
        for changed in ({'objetoContrato': 'Processo seletivo simplificado para contrato temporário'},
                        {'orgaoEntidade': {'cnpj': '00000000000000'}}, {'tipoContrato': {'id': 2}}):
            altered = replace(response, raw=json.dumps(contract | changed).encode())
            self.assertIsNone(pncp_contract(altered, **scope))
