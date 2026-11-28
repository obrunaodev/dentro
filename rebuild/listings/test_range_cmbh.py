"""Regress Câmara date coverage and appointment captions against DOM act bodies."""
from datetime import date
from pathlib import Path
import tempfile
import time
import unittest

from rebuild.core.encoding import canonical
from rebuild.listings.range_cmbh import ISSUER, scan_cmbh
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


ROOT = 'https://camara.example.gov.br/'
PUBLISHER = 'https://dom.example.gov.br/'
API = 'https://api.example.gov.br'
BUNDLE = PUBLISHER + 'js/app.current.js'
ARCHIVE = ROOT + 'appointments'
DAYS = ('2028-03-11', '2028-03-12', '2028-03-13')
WINDOW = tuple(map(date.fromisoformat, (DAYS[0], DAYS[-1])))
PROFILE = {'hosts': ['camara.example.gov.br', 'dom.example.gov.br', 'api.example.gov.br'],
           'publisher_url': PUBLISHER, 'api_origin': API, 'api_path': '/api/v1',
           'archives': [{'id': 'appointments', 'navigation': [ARCHIVE], 'container': 'main',
                         'rows': 'a[href]', 'date': 'a[href]', 'date_style': 'trailing_dmy',
                         'publication_scope': PUBLISHER + 'visualizacao/ato/'}]}
ORG = {'id': 5, 'nome_orgao': ISSUER[0], 'sigla_orgao': ISSUER[1], 'poder': 'L'}
GROUP = 'PORTARIAS Nº 46.731/2028 E 46.732/2028'
NAMED = 'PORTARIA Nº 46.733, DE 11 DE MARÇO DE 2028'


def act(identity):
    return PUBLISHER + f'visualizacao/ato/{identity}'


def summary(edition):
    return API + f'/api/v1/edicoes/{edition}/sumario'


def body(identity):
    return API + f'/api/v1/edicoes/atos/{identity}/publicado'


def lookup(day):
    return API + f'/api/v1/edicoes/buscarpublicacaopordata?data={day}'


def listing(*records):
    return {'success': True, 'data': list(records)}


def entry(identity, title, org=ORG):
    return {'tipo': 'A', 'id': identity, 'descricao': title, 'orgao': org}


def record(identity, edition, title, *paragraphs, org=ORG):
    html = ''.join(f'<p>{paragraph}</p>' for paragraph in paragraphs)
    return {'success': True, 'data': {'id': identity, 'edicao_id': edition, 'titulo_ato': title,
                                     'orgao_id': org['id'], 'orgao': org, 'conteudo_html': html}}


def caption(identity, number):
    return f'<a href="{act(identity)}">Portaria nº {number}/2028 - 11/03/202<b>8</b></a>'


def fixture(*captions):
    return {
        ROOT: f'<a href="{PUBLISHER}">Diário Oficial</a><a href="{ARCHIVE}">Nomeações</a>'.encode(),
        ARCHIVE: ('<main>' + ''.join(captions) + '</main>').encode(),
        PUBLISHER: b'<script src="/js/app.current.js"></script>',
        BUNDLE: (b'env.json /v1/edicoes/buscarpublicacaopordata /sumario /v1/documentos/ visualizacao/ato/'
                 b' "/v1/edicoes/atos/".concat(a,"/publicado")'),
        PUBLISHER + 'env.json': {'VUE_APP_URL_API': API},
        lookup(DAYS[0]): listing({'id': 100, 'dt_publicacao': DAYS[0]}),
        lookup(DAYS[1]): listing({'id': 101, 'dt_publicacao': DAYS[1]}),
        lookup(DAYS[2]): listing(),
        summary(100): listing(entry(200, GROUP), entry(300, 'Outra autoridade', {'nome_orgao': 'Executivo'})),
        summary(101): listing(entry(201, NAMED)),
        body(200): record(200, 100, GROUP, 'PORTARIA Nº 46.731/2028', 'Resolve nomear assessor parlamentar.',
                          'PORTARIA Nº 46.732/2028', 'Resolve NOMEAR, após aprovação no Concurso Público nº 07/2025.'),
        body(201): record(201, 101, NAMED, NAMED, 'Designa vereador para a Comissão Permanente.'),
    }


class CamaraMunicipalArchiveTest(unittest.TestCase):
    def scan(self, pages):
        def network(url, method, body, headers, limit, deadline):
            raw = pages[url]
            if type(raw) is int:
                return Response(url, b'', raw, {})
            return Response(url, raw if isinstance(raw, bytes) else canonical(raw), 200, {})

        with tempfile.TemporaryDirectory() as folder:
            fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 5, network=network)
            result = scan_cmbh(ROOT, WINDOW, fetch, profile=PROFILE)
        return result, {row['url']: row for row in fetch.receipts}

    def test_reads_exact_date_archive_and_uses_numbered_body_sections_for_conflicts(self):
        result, requests = self.scan(fixture(caption(200, '46.733'), caption(200, '46.732'), caption(200, '46.731')))
        archive, appointments = result['archive_coverage']
        self.assertEqual(result['gaps'], [])
        self.assertEqual(archive['state'], 'complete')
        self.assertEqual([(row['date'], row['edition_ids'], row['publication_count']) for row in archive['days']],
                         [(DAYS[0], [100], 1), (DAYS[1], [101], 1), (DAYS[2], [], 0)])
        self.assertEqual(requests[PUBLISHER]['parent'], ROOT)
        self.assertEqual(requests[body(200)]['parent'], summary(100))
        self.assertEqual(requests[summary(100)]['parent'], lookup(DAYS[0]))
        self.assertNotIn(body(300), requests)
        conflict, *confirmations = appointments['caption_resolutions']
        self.assertEqual(conflict['status'], 'conflict')
        self.assertEqual(conflict['linked_url'], act(200))
        self.assertEqual(conflict['linked_publication']['portarias'], [
            {'number': '46731/2028', 'signed_date': None, 'concurso_appointments': []},
            {'number': '46732/2028', 'signed_date': None, 'concurso_appointments': ['07/2025']},
        ])
        replacement, = conflict['named_publications']
        self.assertEqual((replacement['url'], replacement['date']), (act(201), DAYS[1]))
        self.assertEqual(replacement['portarias'], [
            {'number': '46733/2028', 'signed_date': DAYS[0], 'concurso_appointments': []},
        ])
        self.assertEqual([item['status'] for item in confirmations], ['confirmed', 'confirmed'])
        self.assertEqual([entry['date'] for entry in result['publications']], list(DAYS[:2]))

    def test_rejects_body_with_tampered_issuer_edition_or_title(self):
        for key, value in [('orgao', dict(ORG, poder='E')), ('edicao_id', 99), ('titulo_ato', 'Outro ato')]:
            with self.subTest(key=key):
                pages = fixture(caption(200, '46.733'))
                pages[body(201)]['data'][key] = value
                result, _ = self.scan(pages)
                archive, appointments = result['archive_coverage']
                self.assertEqual(archive['state'], 'partial')
                self.assertEqual(archive['days'][1]['state'], 'partial')
                self.assertEqual([act['url'] for act in result['publications']], [act(200)])
                self.assertEqual(appointments['caption_resolutions'][0]['status'], 'unresolved')
                self.assertEqual(result['gaps'][0]['reason'], 'cmbh_dom_act_identity_mismatch')

    def test_repeated_number_does_not_infer_replacement_and_reference_is_not_heading(self):
        pages = fixture(caption(200, '46.733'))
        pages[summary(101)]['data'].append(entry(202, NAMED))
        pages[body(202)] = record(202, 101, NAMED, NAMED, 'Altera a Portaria nº 46.732/2028.')
        result, _ = self.scan(pages)
        _, appointment = result['archive_coverage']
        checked, = appointment['caption_resolutions']
        self.assertEqual(checked['status'], 'ambiguous')
        self.assertEqual([row['url'] for row in checked['named_publications']], [act(201), act(202)])
        self.assertEqual(result['publications'][-1]['portarias'][0]['number'], '46733/2028')

    def test_requires_a_publisher_link_and_retains_captions_when_blocked(self):
        pages = fixture(caption(200, '46.733'))
        pages[ROOT] = f'<a href="{ARCHIVE}">Nomeações</a>'.encode()
        result, requests = self.scan(pages)
        self.assertNotIn(PUBLISHER, requests)
        self.assertEqual(result['archive_coverage'][0]['state'], 'blocked')
        self.assertEqual(result['archive_coverage'][1]['caption_resolutions'][0]['linked_url'], act(200))


if __name__ == '__main__':
    unittest.main()
