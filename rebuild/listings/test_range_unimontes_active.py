"""Exercise authority, temporal and permanent-recruitment boundaries."""
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from rebuild.institutions.source import digest
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_unimontes_active import _availability, _closed_empty, _documents, _observed_on, _prove, _rows, scan_unimontes


HOST = 'https://concurso.unimontes.br'
DEPARTMENT = 'Departamento de Biologia'
ORIGINAL = 'Edital 7 – Departamento de Biologia – Publicado em 5 de maio de 2025'
UPDATE = '2ª Retificação – Edital 7 – Publicada em 20 de maio de 2025'
WINDOW = '01/06/2025 a 30/06/2025'
REGISTRATION = 'inscricaoconcurso.unimontes.br'
INSTITUTION = {'institution_id': 'institution:' + '1' * 64, 'name': 'Universidade Estadual de Montes Claros',
               'government_heading': 'Governo do Estado de Minas Gerais', 'heading_alias': 'Unimontes',
               'permanent_declaration': 'torna pública a abertura de concurso público de provas e títulos para '
               'provimento de cargos da carreira de Professor de Educação Superior', 'jurisdiction_uf': '31'}


def html(path, body):
    return Response(HOST + path, body.encode(), 200, {'content-type': 'text/html'})


def roster(login='07-2025', dates=WINDOW):
    return html('/abertas/', f"""<table><tr><th>Edital</th><th>Departamento</th>
        <th>Período de Inscrição</th><th>Inscrições em</th></tr><tr><td>07/2025</td>
        <td>{DEPARTMENT}</td><td>{dates}</td><td><a href="https://inscricaoconcurso.unimontes.br/login?edital={login}">Link</a>
        </td></tr></table>""")


def archive(extra=''):
    return html('/editais/', f'<a href="/wp-content/uploads/edital.pdf">{ORIGINAL}</a>'
                f'<a href="/wp-content/uploads/retificacao.pdf">{UPDATE}</a>' + extra)


class UnimontesSourceTests(TestCase):
    def test_dated_roster_blocks_past_future_and_mismatched_registration(self):
        key = ('7', '2025')
        self.assertTrue(_rows(roster(), date(2025, 6, 12), REGISTRATION)[key][2])
        self.assertFalse(_rows(roster(), date(2025, 7, 1), REGISTRATION)[key][2])
        self.assertFalse(_rows(roster(), date(2025, 5, 29), REGISTRATION)[key][2])
        with self.assertRaisesRegex(SourceFailure, 'registration_target'):
            _rows(roster('08-2025'), date(2025, 6, 12), REGISTRATION)

    def test_availability_uses_same_origin_and_observed_local_day(self):
        page = roster()
        checksum = digest(page.raw)
        request = {'url': page.url, 'method': 'GET', 'status': 200, 'sha256': checksum,
                   'retrieved_at': '2025-07-01T02:50:00+00:00'}
        observed = _observed_on(SimpleNamespace(receipts=[request]), page)
        self.assertEqual(observed, date(2025, 6, 30))
        act = {'identity': {'issuer_id': INSTITUTION['institution_id'], 'kind': 'edital',
                           'identifier': '7/2025', 'signed_on': '2025-05-04'},
               'source': {'url': HOST + '/opening.pdf', 'document_digest': '1' * 64, 'proof_id': '2' * 64}}
        terminal = html('/encerradas/', '<h2>Concursos Encerrados</h2>')
        observation = _availability(act, page, terminal, observed)
        self.assertEqual(observation['source_identity'], {'url': act['source']['url'],
                         'document_digest': '1' * 64, 'official_gazette_url': None})
        self.assertEqual((observation['state'], observation['observed_on']), ('ongoing', '2025-06-30'))
        self.assertNotEqual(observation['proof_id'],
                            _availability(act, page, html('/encerradas/', '<h2>Changed</h2>'), observed)['proof_id'])
        with self.assertRaisesRegex(SourceFailure, 'observation_date'):
            _observed_on(SimpleNamespace(receipts=[{**request, 'sha256': '3' * 64}]), page)

    def test_scan_uses_receipt_day_for_daily_and_historical_windows(self):
        home_url = 'https://unimontes.br/'
        index_url, archive_url = home_url + 'editais/', HOST + '/editais/'
        page = roster()
        terminal_url = HOST + '/encerradas/'
        pages = {
            home_url: Response(home_url, f'<a href="{index_url}">Editais</a>'.encode(), 200, {}),
            index_url: Response(index_url, f'<a href="{archive_url}">Acesso - Editais</a>'.encode(), 200, {}),
            archive_url: html('/editais/', f'<a href="{page.url}">Inscrições abertas</a>'
                              f'<a href="{terminal_url}">Concursos encerrados</a>'),
            page.url: page,
            terminal_url: html('/encerradas/', '<h2>Concursos Encerrados</h2><h1>Sem Atualizações até o momento</h1>'),
        }
        profile = {'hosts': ['unimontes.br', 'concurso.unimontes.br'], 'institution_root': home_url,
                   'registration_host': REGISTRATION, 'institution': INSTITUTION}
        act = {'identity': {'issuer_id': INSTITUTION['institution_id'], 'kind': 'edital',
                           'identifier': '7/2025', 'signed_on': '2025-05-04'},
               'source': {'url': HOST + '/opening.pdf', 'document_digest': '1' * 64, 'proof_id': '2' * 64}}

        def fetch(url, **_options):
            return pages[url]

        def observe(stamp, end):
            fetch.receipts = [{'url': page.url, 'method': 'GET', 'status': 200, 'sha256': digest(page.raw),
                               'retrieved_at': stamp}]
            return scan_unimontes(home_url, (end, end), fetch, profile, 20)

        with patch('rebuild.listings.range_unimontes_active._prove', return_value=act) as prove:
            for end in (date(2025, 6, 29), date(2025, 6, 30), date(2025, 5, 1)):
                result = observe('2025-07-01T02:59:00+00:00', end)
                self.assertEqual(result['official_acts'], [act])
                self.assertEqual(result['official_act_availability'][0]['observed_on'], '2025-06-30')
                self.assertEqual(prove.call_args.args[-2], date(2025, 6, 30))
            prove.reset_mock()
            expired = observe('2025-07-01T03:01:00+00:00', date(2025, 6, 30))
            self.assertEqual((expired['official_acts'], expired['official_act_availability']), ([], []))
            prove.assert_not_called()

    def test_requires_positive_complete_terminal_check_and_withholds_suspension(self):
        heading = '<h2>Concursos Encerrados</h2><h1>Sem Atualizações até o momento</h1>'
        _closed_empty(html('/encerradas/', heading))
        with self.assertRaisesRegex(SourceFailure, 'terminal_register'):
            _closed_empty(html('/encerradas/', heading + '<table><tr><td>Edital 7/2025</td></tr></table>'))
        with self.assertRaisesRegex(SourceFailure, 'terminal_act'):
            _documents(archive('<a href="/terminal.pdf">Suspensão do edital 7/2025</a>'), '7', '2025')

    def test_permanent_opening_and_signed_retification_are_both_required(self):
        original = ('GOVERNO DO ESTADO DE MINAS GERAIS EDITAL DE CONCURSO PÚBLICO DA UNIVERSIDADE ESTADUAL DE MONTES '
                    'CLAROS - UNIMONTES Nº 07/2025, DE 4 DE MAIO DE 2025 DEPARTAMENTO DE BIOLOGIA '
                    'torna pública a abertura de concurso público de provas e títulos para provimento de cargos '
                    'da carreira de Professor de Educação Superior')
        update = '2ª Retificação do Edital nº 07/2025. Estágio probatório; período de inscrições de ' + WINDOW + '.'
        for first, amendment, expected in ((original, update, 'edital_published'),
                                           (original.replace('provimento de cargos', 'contratação temporária de pessoal'), update,
                                            'permanent_opening'),
                                           (original, update.replace(WINDOW, '01/05/2025 a 30/05/2025'), 'permanent_registration')):
            with self.subTest(expected=expected), patch('rebuild.listings.range_unimontes_active._pdf',
                    side_effect=[([first], '1' * 64), ([amendment], '2' * 64)]):
                args = (None, archive(), INSTITUTION, '7', '2025', DEPARTMENT, WINDOW, date(2025, 6, 12), 20)
                if expected == 'edital_published':
                    self.assertEqual(_prove(*args)['lifecycle'], expected)
                else:
                    with self.assertRaisesRegex(SourceFailure, expected):
                        _prove(*args)
