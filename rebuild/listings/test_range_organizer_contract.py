"""Verify PNCP index lag, exact replay and limited organizer coverage."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.institutions.source import digest
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_organizer_contract import _ORG, _index_url, replay, scan


class OrganizerContractTests(unittest.TestCase):
    def test_discovery_starts_from_issuer_index_and_skips_a_removed_sequence(self):
        cnpj = '12345678000100'
        root = 'https://example.gov.br/acesso/concurso'
        authority = 'https://www.in.gov.br/web/dou/-/portaria-14-2026-7654321'
        window = date(2026, 11, 19), date(2026, 11, 19)
        index = _index_url(cnpj, window, 1)
        contract = f'{_ORG}/{cnpj}/contratos/2026/'
        page = ('<p>O Ministério autorizou <a href="' + authority + '">Portaria 14</a> para 90 vagas, '
                '40 para Especialista, 30 para Técnico e 20 para Advogado.</p>'
                '<p>A Fundação Horizonte (FH) foi definida como banca examinadora do concurso para '
                'Especialista e Técnico. Outra banca será divulgada para Advogado.</p>')
        signed = {'orgaoEntidade': {'cnpj': cnpj}, 'tipoContrato': {'id': 1},
                  'numeroControlePNCP': f'{cnpj}-2-000092/2026', 'nomeRazaoSocialFornecedor': 'Fundação Horizonte',
                  'objetoContrato': 'Organizar e realizar concurso público para o provimento de 70 cargos',
                  'dataAssinatura': '2026-11-18', 'dataPublicacaoPncp': '2026-11-19T12:30:00'}
        seeded = [{'numeroControlePNCP': f'{cnpj}-2-000090/2026'}]
        bodies = {root: {'conteudo': page}, index: {'totalPaginas': 1, 'data': seeded},
                  contract + '92': signed, contract + '93': signed | {
                      'numeroControlePNCP': f'{cnpj}-2-000093/2026',
                      'objetoContrato': 'Organizar e realizar concurso público para o provimento de 90 cargos'}}
        profile = {'issuer_cnpj': cnpj}

        with TemporaryDirectory() as folder:
            path = Path(folder)
            requests = []

            def fetch(url, *, parent, limit, timeout):
                if url == contract + '92' and not any(row['url'] == url for row in requests):
                    requests.append({'url': url, 'parent': parent, 'status': None, 'method': 'GET',
                                     'error': 'transport_TimeoutError'})
                    raise SourceFailure('transport_TimeoutError')
                if url not in bodies:
                    status = 410 if url == contract + '91' else 404
                    requests.append({'url': url, 'parent': parent, 'status': status, 'method': 'GET'})
                    raise SourceFailure(f'http_{status}')
                raw = json.dumps(bodies[url]).encode()
                checksum = digest(raw)
                (path / checksum).write_bytes(raw)
                requests.append({'url': url, 'parent': parent, 'status': 200,
                                 'method': 'GET', 'sha256': checksum})
                return Response(url, raw, 200, {})

            result = scan(root, window, fetch, profile)
            item, = result['official_organizer_updates']
            self.assertEqual(item['authorization_urls'], [authority])
            self.assertEqual(item['roles'], [{'title': 'Especialista', 'vacancies': 40},
                                             {'title': 'Técnico', 'vacancies': 30}])
            self.assertEqual(item['url'], contract + '92')
            self.assertIn((contract + '91', 410), [(r['url'], r['status']) for r in requests])
            self.assertEqual([row['status'] for row in requests if row['url'] == contract + '92'], [None, 200])
            payload = {'root_url': root, 'window': [d.isoformat() for d in window], 'requests': requests}
            self.assertEqual(replay(payload, item, path, profile), item)
            with self.assertRaisesRegex(ValueError, 'replay_changed'):
                replay(payload, item | {'roles': [{'title': 'Advogado', 'vacancies': 20}]}, path, profile)
