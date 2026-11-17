"""Reject unsupported claims in Câmara municipal archive receipts."""
from hashlib import sha256
import json
import unittest

from range_cmbh_receipt import API, API_ORIGIN, CONTESTS, HOUSE, NAME, PUBLISHER, verify_cmbh_archive
from range_receipt import dom_inventory


DAYS = ('2030-06-04', '2030-06-05', '2030-06-06')
BUNDLE = PUBLISHER + 'js/app.demo.js'
APPOINTMENTS = HOUSE + 'transparencia/concursos/2028/nomeacoes'
CONTEST_YEAR = CONTESTS + '/2028'
ISSUER = {'id': 17, 'nome_orgao': NAME, 'sigla_orgao': 'CMBH', 'poder': 'L'}


def listing(day):
    return f'{API}/edicoes/buscarpublicacaopordata?data={day}'


class _Bodies(dict):
    def read(self, key):
        return self[key]


class CamaraMunicipalArchiveEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.receipts, self.bodies = {}, _Bodies()
        self.archive = {'id': 'municipal-legislative-dom', 'kind': 'cmbh_dom_archive', 'state': 'complete',
                        'url': PUBLISHER, 'issuer': NAME, 'listing_urls': list(map(listing, DAYS)), 'days': []}
        self.appointments = {'id': 'municipal-legislative-appointments', 'pages': [], 'caption_resolutions': []}
        self.result = {'root': {'id': 'bh-legislative'}, 'root_url': HOUSE, 'window': [DAYS[0], DAYS[-1]],
                       'archive_coverage': [self.archive, self.appointments], 'gaps': [], 'publications': []}
        self.retain(HOUSE, None, f'<a href="{PUBLISHER}">Diário Oficial</a><a href="{CONTESTS}">Concursos</a>')
        self.retain(CONTESTS, HOUSE, f'<div class="menu-name-menu-concursos"><a href="{CONTEST_YEAR}">2028</a></div>')
        self.retain(CONTEST_YEAR, CONTESTS, f'<a href="{APPOINTMENTS}">Nomeações</a>')
        self.retain(PUBLISHER, HOUSE, '<script src="/js/app.demo.js"></script>')
        self.retain(BUNDLE, PUBLISHER, 'env.json /v1/edicoes/buscarpublicacaopordata /sumario '
                    '"/v1/edicoes/atos/".concat(a,"/publicado")')
        self.retain(PUBLISHER + 'env.json', BUNDLE, {'VUE_APP_URL_API': API_ORIGIN})
        linked = self.add_act(DAYS[0], 38, '44', 'PORTARIA Nº 11.202/2030',
                              'Resolve NOMEAR após aprovação no Concurso Público nº 02/2028.',
                              '11202/2030', None, ['02/2028'])
        named = self.add_act(DAYS[1], 39, '45', 'PORTARIA Nº 11.203, DE 4 DE JUNHO DE 2030',
                             'Resolve designar um vereador para uma comissão.', '11203/2030', DAYS[0], [])
        self.retain(listing(DAYS[2]), BUNDLE, {'success': True, 'data': []})
        self.archive['days'].append({'date': DAYS[2], 'listing_url': listing(DAYS[2]),
                                     'edition_ids': [], 'publication_count': 0, 'state': 'complete'})
        caption = 'Portaria nº 11.203/2030 - 04/06/2030'
        key = self.retain(APPOINTMENTS, CONTEST_YEAR,
                          f'<div class="field-name-body"><a href="{linked["url"]}">{caption}</a></div>')
        self.appointments['pages'] = [{'url': APPOINTMENTS, 'sha256': key}]
        self.appointments['caption_resolutions'] = [
            {'status': 'conflict', 'caption': caption, 'caption_date': DAYS[0], 'claimed_portaria': '11203/2030',
             'listing_url': APPOINTMENTS, 'linked_url': linked['url'], 'linked_publication': linked,
             'named_publications': [named]},
        ]

    def retain(self, url, parent, contents):
        raw = (contents if isinstance(contents, str) else json.dumps(contents)).encode()
        key = sha256(raw).hexdigest()
        self.receipts[url] = (parent, key)
        self.bodies[key] = raw
        return key

    def add_act(self, day, edition, native, title, paragraph, number, signed, contests):
        daily, summary = listing(day), f'{API}/edicoes/{edition}/sumario'
        url, body = f'{PUBLISHER}visualizacao/ato/{native}', f'{API}/edicoes/atos/{native}/publicado'
        self.retain(daily, BUNDLE, {'success': True, 'data': [{'id': edition, 'dt_publicacao': day}]})
        self.retain(summary, daily, {'success': True, 'data': [
            {'tipo': 'A', 'id': int(native), 'descricao': title, 'orgao': ISSUER},
        ]})
        key = self.retain(body, summary, {'success': True, 'data': {
            'id': int(native), 'titulo_ato': title, 'edicao_id': edition, 'orgao_id': ISSUER['id'], 'orgao': ISSUER,
            'conteudo_html': f'<p><strong>{title}</strong></p><p>{paragraph}</p>',
        }})
        portarias = [{'number': number, 'signed_date': signed, 'concurso_appointments': contests}]
        self.archive['days'].append({'date': day, 'listing_url': daily, 'edition_ids': [edition],
                                     'publication_count': 1, 'state': 'complete'})
        self.result['publications'].append(
            {'kind': 'act', 'url': url, 'date': day, 'title': title, 'issuer': NAME, 'issuer_id': ISSUER['id'],
             'publication_id': native, 'edition_id': edition, 'listing_url': summary,
             'body_url': body, 'body_sha256': key, 'portarias': portarias,
             'locator': {'publication_id': native, 'edition_id': edition, 'summary_url': summary}},
        )
        return {'url': url, 'date': day, 'title': title, 'portarias': portarias}

    def verify(self):
        verify_cmbh_archive(self.result, self.receipts, self.bodies, dom_inventory)

    def test_accepts_dated_official_acts_and_rejects_confused_signing_date(self):
        self.verify()
        self.appointments['caption_resolutions'][0]['named_publications'][0]['date'] = DAYS[0]
        with self.assertRaisesRegex(ValueError, 'numbered official acts'):
            self.verify()

    def test_rejects_removing_an_empty_index_or_link_conflict(self):
        self.archive['days'].pop()
        with self.assertRaisesRegex(ValueError, 'full window'):
            self.verify()
        self.setUp()
        self.appointments['caption_resolutions'] = []
        with self.assertRaisesRegex(ValueError, 'caption inventory'):
            self.verify()

    def test_rejects_assigning_the_linked_appointment_to_the_named_act(self):
        self.result['publications'][1]['portarias'][0]['concurso_appointments'] = ['02/2028']
        with self.assertRaisesRegex(ValueError, 'issuer-scoped DOM bodies'):
            self.verify()

    def test_rejects_unrooted_authority_and_unretained_body(self):
        self.retain(HOUSE, None, '<p>No official gazette link</p>')
        with self.assertRaisesRegex(ValueError, 'does not link'):
            self.verify()
        self.setUp()
        self.receipts.pop(self.result['publications'][0]['body_url'])
        with self.assertRaisesRegex(ValueError, 'omitted an act body gap'):
            self.verify()
