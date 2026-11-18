"""Check current recruitment status gating and exact institutional opening scope."""
from datetime import date, timedelta
import json
import unittest

from rebuild.listings.range_active_index import (_material_status, _mg_candidate_batch, _mg_candidate_list, _pbh_pdf_scope,
                                                  _status, _status_date)
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_ibgp_status import _matches, _status_route


class ActiveIndexTests(unittest.TestCase):
    def test_mg_rotates_older_candidates_without_losing_current_prefix(self):
        candidates = list(range(88))
        start = date(2026, 11, 18)
        batches = [_mg_candidate_batch(candidates, start + timedelta(days=day)) for day in range(4)]
        self.assertTrue(all(batch[:8] == candidates[:8] and 8 < len(batch) <= 32 for batch in batches))
        self.assertEqual(set().union(*map(set, batches)), set(candidates))

    def test_mg_keeps_older_numbered_notices_in_recent_first_order(self):
        scope = 'https://www.mg.gov.br/planejamento'
        html = ('<a href="busca-documentos?q=&quot;Área%20A&quot;&amp;f=2">Edital Escola nº 1/2024</a>'
                '<a href="busca-documentos?q=two">Edital Escola nº 2/2025</a>'
                '<a href="outro-portal?q=three">Edital Escola nº 3/2026</a>'
                '<a href="busca-documentos?q=four">Edital Escola nº 4/2027</a>')
        response = Response(scope + '/concursos', html.encode(), 200, {})
        gaps = []
        found = _mg_candidate_list(response, scope, 2026, gaps)
        self.assertEqual([title for title, _ in found], ['Edital Escola nº 2/2025', 'Edital Escola nº 1/2024'])
        self.assertEqual(found[1][1], scope + '/busca-documentos?q=%22%C3%81rea%20A%22&f=2')
        self.assertEqual(gaps, [{'reason': 'active_mg_candidate_portal_unqualified',
                                 'url': scope + '/outro-portal?q=three'}])

    def test_current_status_material_uses_semantics_and_tracks_observation_date_separately(self):
        root = 'https://novo.ibgpconcursos.com.br/rest/concurso/'
        statuses = {'kind': 'official_banca_status', 'status': 'ongoing', 'registration': 'closed', 'source_id': 12}
        old = dict(statuses, receipts=[{'url': root + 'emAndamento', 'sha256': 'a' * 64}])
        new = dict(statuses, receipts=[{'url': root + 'emAndamento', 'sha256': 'b' * 64}])
        self.assertEqual(_material_status(old), _material_status(new))
        receipts = [dict(old['receipts'][0], method='GET', status=200, retrieved_at='2026-11-19T01:15:00+00:00')]
        self.assertEqual(_status_date(old, receipts), '2026-11-18')
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_status_time_unverified'):
            _status_date(new, receipts)

    def test_registration_homologation_does_not_end_the_contest(self):
        item = {'attachments': [{'title': 'Homologação das inscrições'}]}
        self.assertEqual(_status(item), 'no_terminal_act_in_observed_history')
        item['attachments'].append({'title': 'Homologação do Resultado Final'})
        self.assertEqual(_status(item), 'closure_act_requires_original')
        self.assertEqual(_status(dict(item, pagination=True)), 'closure_check_incomplete')

    def test_banca_status_requires_the_employer_and_issuer_notice_identity(self):
        rows = [{'nome': 'Concurso Público do Instituto Municipal - Edital nº 001/2026', 'id': 12},
                {'nome': 'Concurso Público do Outro Instituto - Edital nº 001/2026', 'id': 13},
                {'nome': 'Concurso Público do Instituto Municipal - Edital nº 002/2026', 'id': 14}]
        response = Response('https://novo.ibgpconcursos.com.br/rest/concurso/emAndamento', json.dumps(rows).encode(),
                            200, {})
        self.assertEqual(_matches(response, 'Instituto Municipal', '1/2026'), [rows[0]])
        self.assertEqual(_matches(response, 'Instituto Municipal', '1/2025'), [])

    def test_banca_endpoint_requires_a_current_browser_route(self):
        script = Response('https://novo.ibgpconcursos.com.br/js/concurso2.js?v=3',
                          b'this.listaInscricoesEmAndamento = function(sucesso,erro){\r\n'
                          b' this.getRest(this.path+"emAndamento",null,sucesso,erro,false);\r\n}', 200, {})
        fetch = lambda url, parent: Response(url, b'[]', 200, {})
        result = _status_route(script, 'listaInscricoesEmAndamento', 'emAndamento', fetch)
        self.assertTrue(result.url.endswith('/rest/concurso/emAndamento'))
        with self.assertRaisesRegex(SourceFailure, 'active_ibgp_status_route_unverified'):
            _status_route(script, 'listaInscricoesEmAndamento', 'encerradas', fetch)

    def test_pbh_edital_requires_signed_scope_and_complete_pages(self):
        pages = [
            'CONCURSO PÚBLICO DO INSTITUTO MUNICIPAL\nEDITAL Nº 01/2026\n'
            'CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS\n'
            'O Instituto Municipal e a banca tornam público e estabelecem normas para a realização de Concurso Público.\n'
            'Página 1 de 2',
            'Belo Horizonte, 07 de julho de 2026.\nDiretora do Instituto Municipal\nPágina 2 de 2',
        ]
        _pbh_pdf_scope(pages, '1/2026', 'Instituto Municipal', '2026-07-07')
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_opening_pdf_signature_unverified'):
            _pbh_pdf_scope(pages, '1/2026', 'Instituto Municipal', '2026-07-08')
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_opening_pdf_page_unverified'):
            _pbh_pdf_scope(pages[:1], '1/2026', 'Instituto Municipal', '2026-07-07')


if __name__ == '__main__':
    unittest.main()
