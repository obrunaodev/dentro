"""Check current recruitment status gating and exact institutional opening scope."""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

from rebuild.institutions.source import digest
from rebuild.listings.range_active_index import (_material_status, _mg_candidate_batch, _mg_candidate_list,
                                                  _pbh_opening_source, _pbh_pdf_scope,
                                                  _status, _status_date, scan_active_index, verify_active_availability)
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_ibgp_status import _matches, _status_route
from rebuild.listings.range_mg_gallery import recover_gallery
from rebuild.listings.range_pbh_roles import offered_roles
from rebuild.listings.range_pbh_self_run import signed_municipal_opening, status_from_detail
from rebuild.listings.test_range_pbh_recruitment import ARCHIVE, CONTEST, CONTEST_MODE, FILE, HOME, LINK, attachment, detail, index


class AvailabilityFixture:
    def __init__(self, location, *, failed=False, conflict=False, terminal=False, entries=None,
                 attachment_date='17/11/2026', detail_retrieved='2026-11-18T12:00:00+00:00'):
        self.location, self.failed, self.conflict, self.terminal = location, failed, conflict, terminal
        self.entries = dict(entries) if entries is not None else {CONTEST: 'Saúde – Edital nº 01/2025'}
        self.attachment_date = attachment_date
        self.detail_retrieved = detail_retrieved
        self.receipts = []
        self.bodies = {}

    def __call__(self, url, *, parent=None):
        states = ('Todos', 'Novos Processos Seletivos', 'Em andamento', 'Homologados')
        selected = parse_qs(urlsplit(url).query).get('field_situacao_processo_seletivo_value', ['All'])[0]
        if url == HOME:
            body = f'<a href="{ARCHIVE}">Oportunidades de Trabalho</a>'
        elif url in self.entries:
            title = 'Suspensão do Concurso' if self.terminal else 'Nomeação'
            body = detail(CONTEST_MODE, '29/03/2025', '17/11/2026',
                          attachments=[attachment(title, self.attachment_date)])
        else:
            if selected == '3' and self.failed:
                raise SourceFailure('transport_timeout')
            listed = selected == self.location or self.conflict and selected == '1'
            entries = self.entries.items() if listed else ()
            body = index('All' if selected == 'All' else CONTEST_MODE, entries=entries)
            options = ['<option value="' + value + ('" selected>' if value == selected else '">') + label + '</option>'
                       for value, label in zip(('All', '1', '2', '3'), states)]
            body = body.replace('<option value="All" selected>Todos</option></select>\n        <select name="field_modalidade',
                                ''.join(options) + '</select>\n        <select name="field_modalidade')
        raw = body.encode()
        self.bodies[digest(raw)] = raw
        retrieved = self.detail_retrieved if url in self.entries else '2026-11-18T12:00:00+00:00'
        self.receipts.append({'url': url, 'parent': parent, 'method': 'GET', 'status': 200,
                              'sha256': digest(raw), 'retrieved_at': retrieved})
        return Response(url, raw, 200, {})


class ActiveIndexTests(unittest.TestCase):
    def test_pbh_rotates_beyond_the_first_page_and_replays_legacy_selection(self):
        entries = [(HOME + f'saude/oportunidades-de-trabalho/novo-{n:02}', f'Saúde – Edital nº {n:02}/2026')
                   for n in range(1, 70)]
        first = date(2026, 11, 18)
        covered = set()
        for offset in range(3):
            day = first + timedelta(days=offset)
            fetch = AvailabilityFixture('2', entries=reversed(entries))
            result = scan_active_index(HOME, (day, day), fetch, {'active_index_family':'pbh'}, 0)
            batch = {item['url'] for item in result['active_candidates']}
            self.assertTrue(0 < len(batch) <= 32)
            self.assertFalse(covered & batch)
            covered.update(batch)
        self.assertEqual(covered, {url for url, _ in entries})
        legacy = AvailabilityFixture('2', entries=entries)
        old = scan_active_index(HOME, (day, day), legacy, {'active_index_family':'pbh'}, 0, pbh_roster_version=1)
        self.assertEqual([item['url'] for item in old['active_candidates']], [url for url, _ in entries[:32]])
        old.pop('pbh_roster_version')
        old.update(root={'id':'bh-active-recruitment'}, root_url=HOME,
                   requests=legacy.receipts, window=[day.isoformat()] * 2)
        with tempfile.TemporaryDirectory() as folder:
            for checksum, raw in legacy.bodies.items():
                (Path(folder) / checksum).write_bytes(raw)
            self.assertEqual(verify_active_availability(old, Path(folder)), [])

    def test_availability_requires_positive_official_membership_or_terminal_caption(self):
        as_of = date(2026, 11, 18)
        anchor = {'detail_url': CONTEST, 'identity': {'issuer_id': 'institution:' + 'b' * 64,
                  'kind': 'edital', 'identifier': '1/2025', 'signed_on': '2025-03-29'},
                  'source_identity': {'url': FILE, 'official_gazette_url': LINK, 'document_digest': 'e' * 64}}
        profile = {'active_index_family': 'pbh'}
        for options, reasons in (
                ({'location': '3'}, ['official_portal_homologados_membership']),
                ({'location': '1', 'terminal': True}, ['official_portal_terminal_caption_conflict']),
                ({'location': '3', 'failed': True}, []),
                ({'location': '3', 'conflict': True}, []),
                ({'location': 'absent'}, [])):
            with self.subTest(options=options):
                fetch = AvailabilityFixture(**options)
                result = scan_active_index(HOME, (as_of, as_of), fetch, profile, 100, anchors=[anchor])
                values = result['official_act_availability']
                self.assertEqual([row['reason'] for row in values], reasons)
                self.assertEqual(result['official_acts'], [])
                for row in values:
                    self.assertEqual((row['state'], row['observed_on'], row['identity']),
                                     ('withheld', as_of.isoformat(), anchor['identity']))
                    self.assertIn(row['observation_source']['document_digest'], {r['sha256'] for r in fetch.receipts})
                if values:
                    for item in result['archive_coverage']:
                        self.assertIn(item['sha256'], fetch.bodies)
                    result.update(root={'id': 'bh-active-recruitment'}, root_url=HOME,
                                  requests=fetch.receipts, window=[as_of.isoformat()] * 2)
                    with tempfile.TemporaryDirectory() as folder:
                        path = Path(folder)
                        for key, raw in fetch.bodies.items():
                            (path / key).write_bytes(raw)
                        self.assertEqual(verify_active_availability(result, path), values)
                        values[0]['observed_on'] = '2026-12-01'
                        with self.assertRaisesRegex(SourceFailure, 'active_index_availability_replay_mismatch'):
                            verify_active_availability(result, path)

    def test_current_capture_checks_terminal_acts_after_the_requested_window(self):
        day = date(2026, 11, 17)
        anchor = {'detail_url': CONTEST, 'identity': {'issuer_id': 'institution:' + 'b' * 64,
                  'kind': 'edital', 'identifier': '1/2025', 'signed_on': '2025-03-29'},
                  'source_identity': {'url': FILE, 'official_gazette_url': LINK, 'document_digest': 'e' * 64}}
        profile = {'active_index_family': 'pbh'}
        for version, terminal in ((3, False), (4, True)):
            with self.subTest(version=version):
                fetch = AvailabilityFixture('1', terminal=True, attachment_date='18/11/2026')
                result = scan_active_index(HOME, (day, day), fetch, profile, 100,
                                           anchors=[anchor], pbh_roster_version=version)
                detail, = result['active_candidates']
                self.assertEqual(detail['closure_check'] == 'closure_act_requires_original', terminal)
                values = result['official_act_availability']
                self.assertEqual([row['state'] for row in values], ['withheld'] if terminal else [])
                if terminal:
                    self.assertEqual(values[0]['observed_on'], '2026-11-18')
                result.update(root={'id': 'bh-active-recruitment'}, root_url=HOME, requests=fetch.receipts,
                              window=[day.isoformat()] * 2)
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder)
                    for key, raw in fetch.bodies.items():
                        (path / key).write_bytes(raw)
                    self.assertEqual(verify_active_availability(result, path), values)

    def test_current_capture_with_roster_and_detail_on_different_days_is_held(self):
        day = date(2026, 11, 17)
        fetch = AvailabilityFixture('1', detail_retrieved='2026-11-19T03:01:00+00:00')
        result = scan_active_index(HOME, (day, day), fetch, {'active_index_family': 'pbh'}, 0)
        self.assertEqual(result['active_candidates'], [])
        self.assertEqual(result['official_act_availability'], [])
        self.assertIn('active_pbh_history_day_conflict', [gap['reason'] for gap in result['gaps']])

    def test_mg_rotates_older_candidates_without_losing_current_prefix(self):
        candidates = [(f'Edital Escola nº {n}/{2026 if n <= 28 else 2025}', f'https://www.mg.gov.br/{n}')
                      for n in range(1, 89)]
        start = date(2026, 11, 18)
        batches = [_mg_candidate_batch(candidates, start + timedelta(days=day)) for day in range(15)]
        self.assertTrue(all(batch[:28] == candidates[:28] and 28 < len(batch) <= 32 for batch in batches))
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

    def test_mg_legacy_gallery_requires_the_exact_current_browser_term(self):
        scope = 'https://www.mg.gov.br/planejamento'
        search = scope + '/busca-documentos'
        autocomplete = '/planejamento/entity_reference_autocomplete/taxonomy_term/default/' + 'x' * 43
        tag, selected = 'Concurso Regional', 'Concurso Regional (42)'
        suggestion = 'https://www.mg.gov.br' + autocomplete + '?' + urlencode({'q': tag})
        filters = {'texto': '', 'shs_term_node_tid_depth': 'All', 'field_tags_tid': tag}
        legacy = search + '?' + urlencode(dict(filters, **{'data_filter[min][date]': '', 'data_filter[max][date]': ''}))
        adapted = search + '?' + urlencode(dict(filters, field_tags_tid=selected,
                                                **{'data_filter[min]': '', 'data_filter[max]': ''}))
        form = f"""<form method="get" action="/planejamento/busca-documentos" class="views-exposed-form">
            <input name="texto"><select name="shs_term_node_tid_depth"></select>
            <input name="field_tags_tid" value="{selected}" data-autocomplete-path="{autocomplete}">
            <input name="data_filter[min]"><input name="data_filter[max]"></form>""".encode()
        reference = Response(search, form, 200, {})
        suggestions = [{'label': tag, 'value': selected}]
        calls = []

        def fetch(url, *, parent, limit=0):
            calls.append((url, parent))
            return Response(url, json.dumps(suggestions).encode() if url == suggestion else form, 200, {})

        self.assertEqual(recover_gallery(fetch, legacy, scope, reference, SourceFailure('http_500')).url, adapted)
        self.assertEqual(calls, [(suggestion, search), (adapted, suggestion)])
        suggestions[0]['label'] += ' Outra'
        with self.assertRaisesRegex(SourceFailure, 'active_mg_search_term_unverified'):
            recover_gallery(fetch, legacy, scope, reference, SourceFailure('http_500'))
        with self.assertRaisesRegex(SourceFailure, 'http_403'):
            recover_gallery(fetch, legacy, scope, reference, SourceFailure('http_403'))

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
        item['attachments'].append({'title': 'Homologação do resultado final das inscrições'})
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

    def test_pbh_distinguishes_the_dom_issue_from_the_portal_attachment_date(self):
        row = {'title': 'Edital SEM N° 003/2026', 'date': '2026-06-16', 'attachment_urls': [LINK, FILE]}
        item = {'title': 'Educação -Edital Nº 003/2026 -Concurso Público',
                'detail': {'publication_date': '2026-06-13'}, 'attachments': [row]}
        self.assertEqual(_pbh_opening_source(item), ('3/2026', '2026-06-13', LINK, FILE))
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_opening_row_unverified'):
            _pbh_opening_source(item, roster_version=2)
        row['title'] += ' - Prorrogação'
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_opening_row_unverified'):
            _pbh_opening_source(item)

    def test_pbh_self_run_print_corresponds_to_the_dom_and_keeps_distinct_dates(self):
        issuer = 'Secretaria Municipal de Educação'
        declaration = (f'O Município de Belo Horizonte, por intermédio da {issuer}, estabelecida nesta Capital, '
                       'torna público que estarão abertas, conforme item 1, as inscrições para o Concurso Público.')
        pages = [
            'EDITAL: EDITAL 03/2026 Edição: 10 | 1ª Edição | Ano X | Publicada em: 13/06/2026\n'
            f'SEM - {issuer}\nEDITAL 03/2026\n{declaration}\n{LINK} 1/2',
            'período das 00h00 do dia 21/12/2026 às 23h59 do dia 19/01/2027, em horário local.\n'
            f'Belo Horizonte, 12 de junho de 2026\nNome da signatária\n{issuer}\n{LINK} 2/2',
        ]
        issue = {'issuer': issuer, 'issuer_abbreviation': 'SEM', 'publisher_html': f'<p>{declaration}</p>'}
        self.assertEqual(signed_municipal_opening(pages, '3/2026', '2026-06-13', issue, LINK, 'educacao'), '2026-06-12')
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_dom_print_opening_unverified'):
            signed_municipal_opening(pages, '3/2026', '2026-06-16', issue, LINK, 'educacao')
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_dom_opening_body_unverified'):
            signed_municipal_opening(pages, '3/2026', '2026-06-13', dict(issue, publisher_html='<p>wrong</p>'),
                                     LINK, 'educacao')
        body_digest = 'a' * 64
        receipts = [{'url': CONTEST, 'sha256': body_digest, 'method':'GET', 'status': 200,
                     'retrieved_at': '2026-11-18T12:00:00+00:00'}]
        item = {'url': CONTEST, 'detail': {'sha256': body_digest, 'registration_period': ['2026-12-21', '2027-01-19']}}
        self.assertEqual(status_from_detail(item, pages, '5', receipts)['registration'], 'scheduled')
        receipts[0]['retrieved_at'] = '2027-01-20T12:00:00+00:00'
        with self.assertRaisesRegex(SourceFailure, 'active_pbh_ongoing_status_unqualified'):
            status_from_detail(item, pages, '5', receipts)

    def test_complete_pbh_vacancy_annex_controls_it_classification(self):
        headers = ('Cargo', 'Disciplina/ Especialidade', 'Habilitação Exigida', 'Área de Atuação',
                   'Número de Vagas', 'Vagas Ampla Concorrência', 'Vagas candidatos Negros',
                   'Vagas candidatos com deficiência', 'Jornada de Trabalho', 'Vencimento Inicial')
        heading = 'Cargo efetivo a ser provido na PBH     Licenciatura equivalente da PND'
        for specialty, status in (('Geografia', 'ineligible'), ('Informática', 'eligible'), ('Área interdisciplinar', None)):
            with self.subTest(specialty=specialty):
                cells = ('Professor Municipal', specialty, 'Licenciatura', 'Escola', '3', '1', '1', '1', '20h', 'R$ 50')
                html = '<table>' + ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>'
                                          for row in (headers, cells)) + '</table>'
                pages = [f'ANEXO II\n{heading}\nProfessor Municipal de {specialty}    Licenciatura\nANEXO III']
                result = offered_roles(None, {'attachments': []}, pages, html, 0)
                self.assertEqual(result.get('it_status'), status)
                if status:
                    self.assertEqual(result['it_role_inventory']['rows'][0]['vacancies'], 3)
                conflicting = [pages[0].replace('ANEXO III', 'Professor Municipal de Outra    Licenciatura\nANEXO III')]
                self.assertEqual(offered_roles(None, {'attachments': []}, conflicting, html, 0), {})
                revised = {'attachments': [{'title': 'Retificação ao edital', 'date': '2026-10-03'}]}
                self.assertEqual(offered_roles(None, revised, pages, html, 0), {})


if __name__ == '__main__':
    unittest.main()
