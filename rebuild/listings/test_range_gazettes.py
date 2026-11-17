"""Exercise the gazette protocols through deterministic public-response shapes."""
import base64
from datetime import date
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest

from rebuild.listings.range_gazettes import pdf_from_edition, scan_bh, scan_mg


DAY = date(2025, 3, 21)
PDF = b'%PDF-1.7\n' + b'fixture' * 25 + b'\n%%EOF\n'
CMS_PREFIX = bytes.fromhex('308006092a864886f70d010702a080308006092a864886f70d010701a08004')
MG_HOST = 'jornal.example.gov.br'
MG_ROOT = f'https://{MG_HOST}/'
MG_JOURNAL = MG_ROOT + 'api/v1/Jornal/'
TOKEN_URL = MG_ROOT + 'api/v1/Autenticacao/Autenticar'
MG_PROFILE = {'hosts': [MG_HOST], 'bearer_hosts': [MG_HOST], 'reader_path': '/api/v1/Jornal/',
              'token_paths': ['/api/v1/Autenticacao/Autenticar']}
MG_BUNDLE = MG_ROOT + 'main-APP1.js'
MG_LOOKUP = MG_JOURNAL + f'ObterEdicaoPorDataPublicacao?dataPublicacao={DAY}'
MG_EXTRA = MG_JOURNAL + 'ObterEdicaoPorId/9'
MG_SHELL = {MG_ROOT: b'<script src="main-APP1.js"></script>',
            MG_BUNDLE: b'Jornal/ObterEdicaoPorDataPublicacao Jornal/ObterEdicaoPorId Autenticacao/Autenticar'}
BH_WEB = 'dom.example.gov.br'
BH_API_HOST = 'dom-api.example.gov.br'
BH_ROOT = f'https://{BH_WEB}/'
BH_ORIGIN = f'https://{BH_API_HOST}'
BH_API = BH_ORIGIN + '/api/v1'
BH_PROFILE = {'hosts': [BH_WEB, BH_API_HOST], 'api_origin': BH_ORIGIN, 'api_path': '/api/v1'}
BH_BUNDLE = BH_ROOT + 'js/app.app1.js'
BH_LOOKUP = BH_API + f'/edicoes/buscarpublicacaopordata?data={DAY}'
BH_SHELL = {BH_ROOT: b'<script src="/js/app.app1.js"></script>',
            BH_BUNDLE: b'env.json /v1/edicoes/buscarpublicacaopordata /sumario /v1/documentos/ visualizacao/ato/',
            BH_ROOT + 'env.json': {'VUE_APP_URL_API': BH_ORIGIN}}


class PublicBoundary:
    def __init__(self, responses):
        self.responses = {url: iter(value) if isinstance(value, tuple) else value for url, value in responses.items()}
        self.calls = []

    def __call__(self, url, **options):
        self.calls.append((url, options))
        value = self.responses[url]
        if hasattr(value, '__next__'):
            value = next(value)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, int):
            return SimpleNamespace(url=url, status=value, raw=b'', headers={})
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        return SimpleNamespace(url=url, status=200, raw=raw, headers={})


def mg_data(title=None, *, dated=str(DAY), page=1, total=1, single=True, include_extra=True):
    if title is None:
        return {'dados': None, 'erros': []}
    cadernos = [{'id': 8, 'descricao': 'Executivo'}]
    if include_extra:
        cadernos.append({'id': 9, 'descricao': 'Extra'})
    signed_pdf = CMS_PREFIX + bytes([0x81, len(PDF)]) + PDF + b'signer metadata' * 200
    file = base64.b64encode(signed_pdf).decode()
    archive = {'descricaoCaderno': title, 'arquivo': file, 'pagina': page,
               'totalPaginas': total, 'arquivoUnico': single}
    return {'dados': {'dataPublicacao': dated, 'cadernos': cadernos, 'arquivoCadernoPrincipal': archive},
            'erros': []}


def bh_list(*rows):
    return {'success': True, 'data': list(rows), 'message': 'ok'}


def bh_edition(identity, publication=str(DAY), kind='P'):
    document = {'extensao': 'pdf', 'mimetype': 'application/pdf', 'nome_minio': f'document-{identity}',
                'prefix': '20250320', 'hash_arquivo': sha256(PDF).hexdigest(), 'size': str(len(PDF))}
    return {'id': identity, 'dt_publicacao': publication, 'numero_edicao': 3,
            'tipo_edicao': kind, 'documento_jornal': document}


def bh_act(identity):
    return {'tipo': 'A', 'id': identity, 'descricao': f'Decreto {identity}',
            'orgao': {'nome_orgao': 'Gabinete do Prefeito'}}


class MinasGazetteTest(unittest.TestCase):
    def test_retries_same_day_once_on_http_401_and_accepts_confirmed_empty(self):
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: (ValueError('http_401'), mg_data()),
                                               TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        self.assertEqual(result, {'editions': [], 'publications': [], 'gaps': []})
        self.assertEqual([url for url, _ in fetch.calls], [MG_ROOT, MG_BUNDLE, MG_LOOKUP, TOKEN_URL, MG_LOOKUP])
        self.assertIsNone(fetch.calls[2][1]['headers'])
        self.assertEqual(fetch.calls[4][1]['headers'], {'Authorization': 'Bearer publisher-session'})
        self.assertEqual(fetch.calls[4][1]['parent'], MG_BUNDLE)

    def test_reuses_the_day_session_for_additional_cadernos(self):
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: (401, mg_data('Executivo')),
                                               MG_EXTRA: mg_data('Extra'),
                                               TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([item['id'] for item in result['editions']], [8, 9])
        self.assertEqual([url for url, _ in fetch.calls].count(TOKEN_URL), 1)
        self.assertEqual(fetch.calls[-1][1]['headers'], {'Authorization': 'Bearer publisher-session'})
        self.assertNotIn('publisher-session', json.dumps(result))

    def test_keeps_http_403_and_second_401_as_coverage_gaps(self):
        for sequence, expected in [(ValueError('http_403'), [MG_LOOKUP]),
                                   ((401, 401), [MG_LOOKUP, TOKEN_URL, MG_LOOKUP])]:
            with self.subTest(expected=expected):
                fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: sequence,
                                                       TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
                result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
                self.assertEqual(result['gaps'][0]['status'], 'incomplete')
                self.assertEqual([url for url, _ in fetch.calls][2:], expected)

    def test_uses_publisher_day_inventory_and_anonymous_session_for_extra(self):
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: mg_data('Executivo'), MG_EXTRA: mg_data('Extra'),
                                               TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        regular, extra = result['editions']
        self.assertEqual([regular['id'], extra['id']], [8, 9])
        self.assertEqual(result['gaps'], [])
        self.assertEqual(regular['pdf_url'], MG_LOOKUP)
        self.assertEqual(extra['pdf_url'], MG_EXTRA)
        self.assertEqual(pdf_from_edition(json.dumps(mg_data('Extra')).encode(), extra), PDF)
        calls = dict(fetch.calls)
        self.assertEqual(calls[TOKEN_URL]['method'], 'POST')
        self.assertEqual(calls[TOKEN_URL]['body'], b'{}')
        self.assertEqual(calls[MG_EXTRA]['headers'], {'Authorization': 'Bearer publisher-session'})
        self.assertEqual(calls[MG_EXTRA]['parent'], MG_LOOKUP)
        self.assertNotIn('publisher-session', json.dumps(result))

    def test_detects_and_collects_split_archive_pages(self):
        detail = MG_JOURNAL + 'ObterEdicaoPorId/8?pagina=2'
        first = mg_data('Executivo', total=2, single=False, include_extra=False)
        second = mg_data('Executivo', page=2, total=2, single=False, include_extra=False)
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: first, detail: second,
                                               TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        self.assertEqual(result['gaps'], [])
        parts = result['editions'][0]['pdf_parts']
        self.assertEqual([(part['pdf_page_offset'], part['pdf_expected_pages']) for part in parts], [(0, 1), (1, 1)])
        self.assertEqual(pdf_from_edition(json.dumps(first).encode(), parts[0]), PDF)
        self.assertEqual(pdf_from_edition(json.dumps(second).encode(), parts[1]), PDF)

    def test_keeps_edition_when_additional_caderno_is_unresolved(self):
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: mg_data('Executivo'),
                                               MG_EXTRA: mg_data('Extra', dated='2025-03-20'),
                                               TOKEN_URL: {'dados': 'publisher-session', 'erros': []}}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        self.assertEqual([item['id'] for item in result['editions']], [8, 9])
        self.assertNotIn('pdf_url', result['editions'][1])
        self.assertEqual(result['gaps'][0]['status'], 'incomplete')

    def test_distinguishes_official_empty_from_unrecognized_or_unreadable_route(self):
        empty = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: mg_data()}))
        changed = PublicBoundary({MG_ROOT: b'<script src="https://other.gov.br/main.js"></script>'})
        blocked = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: 403}))
        self.assertEqual(scan_mg(MG_ROOT, DAY, empty, profile=MG_PROFILE), {'editions': [], 'publications': [], 'gaps': []})
        self.assertEqual(scan_mg(MG_ROOT, DAY, changed, profile=MG_PROFILE)['gaps'][0]['status'], 'unsupported')
        self.assertEqual(len(changed.calls), 1)
        self.assertEqual(scan_mg(MG_ROOT, DAY, blocked, profile=MG_PROFILE)['gaps'][0]['status'], 'incomplete')

    def test_uses_only_the_profile_authorized_root_and_session_path(self):
        fetch = PublicBoundary({})
        profile = dict(MG_PROFILE, bearer_hosts=['unrelated.example.gov.br'])
        result = scan_mg(MG_ROOT, DAY, fetch, profile=profile)
        self.assertEqual(result['gaps'][0]['status'], 'unsupported')
        self.assertEqual(fetch.calls, [])

    def test_rejects_truncated_cms_payload_even_if_trailer_contains_pdf_markers(self):
        value = mg_data('Executivo', include_extra=False)
        malformed = CMS_PREFIX + bytes([0x82, 0xff, 0xff]) + PDF
        value['dados']['arquivoCadernoPrincipal']['arquivo'] = base64.b64encode(malformed).decode()
        fetch = PublicBoundary(dict(MG_SHELL, **{MG_LOOKUP: value}))
        result = scan_mg(MG_ROOT, DAY, fetch, profile=MG_PROFILE)
        self.assertIn('incomplete encapsulated PDF', result['gaps'][0]['reason'])
        self.assertNotIn('pdf_url', result['editions'][0])


class MunicipalGazetteTest(unittest.TestCase):
    def test_collects_ordinary_and_extra_summaries_with_verified_pdf_metadata(self):
        ordinary = f'{BH_API}/edicoes/4/sumario'
        extra = f'{BH_API}/edicoes/5/sumario'
        nested = {'tipo': 'O', 'filhos': [{'tipo': 'O', 'filhos': [bh_act(12)]}]}
        fetch = PublicBoundary(dict(BH_SHELL, **{BH_LOOKUP: bh_list(bh_edition(4), bh_edition(5, kind='S')),
                                               ordinary: bh_list(nested), extra: bh_list(bh_act(13))}))
        result = scan_bh(BH_ROOT, DAY, fetch, profile=BH_PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([row['edition_type'] for row in result['editions']], ['P', 'S'])
        self.assertEqual([row['locator']['edition_id'] for row in result['publications']], [4, 5])
        self.assertEqual(result['publications'][0]['url'], BH_ROOT + 'visualizacao/ato/12')
        self.assertEqual(result['publications'][0]['body_url'], BH_API + '/edicoes/atos/12/publicado')
        edition = result['editions'][0]
        self.assertEqual(edition['pdf_url'], BH_API + '/documentos/document-4?prefix=20250320')
        self.assertEqual(pdf_from_edition(PDF, edition), PDF)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            pdf_from_edition(PDF.replace(b'fixture', b'changed'), edition)

    def test_preserves_healthy_summary_when_an_independent_edition_fails(self):
        ordinary = f'{BH_API}/edicoes/4/sumario'
        extra = f'{BH_API}/edicoes/5/sumario'
        fetch = PublicBoundary(dict(BH_SHELL, **{BH_LOOKUP: bh_list(bh_edition(4), bh_edition(5, kind='S')),
                                               ordinary: bh_list(bh_act(12)), extra: 502}))
        result = scan_bh(BH_ROOT, DAY, fetch, profile=BH_PROFILE)
        self.assertEqual([row['id'] for row in result['editions']], [4, 5])
        self.assertEqual([row['title'] for row in result['publications']], ['Decreto 12'])
        self.assertEqual(result['gaps'][0]['url'], extra)

    def test_rejects_unreviewed_pagination_and_wrong_date_as_incomplete(self):
        for body in [dict(bh_list(), next_page_url=BH_LOOKUP + '&page=2'), bh_list(bh_edition(4, '2025-03-20'))]:
            with self.subTest(response=body):
                fetch = PublicBoundary(dict(BH_SHELL, **{BH_LOOKUP: body}))
                result = scan_bh(BH_ROOT, DAY, fetch, profile=BH_PROFILE)
                self.assertEqual(result['editions'], [])
                self.assertEqual(result['gaps'][0]['status'], 'incomplete')

    def test_empty_day_needs_success_and_unexpected_api_origin_is_not_contacted(self):
        fetch = PublicBoundary(dict(BH_SHELL, **{BH_LOOKUP: bh_list()}))
        self.assertEqual(scan_bh(BH_ROOT, DAY, fetch, profile=BH_PROFILE), {'editions': [], 'publications': [], 'gaps': []})
        blocked = PublicBoundary(dict(BH_SHELL, **{BH_ROOT + 'env.json': {'VUE_APP_URL_API': 'https://other.gov.br'}}))
        result = scan_bh(BH_ROOT, DAY, blocked, profile=BH_PROFILE)
        self.assertEqual(result['gaps'][0]['status'], 'unsupported')
        self.assertEqual(len(blocked.calls), 3)


if __name__ == '__main__':
    unittest.main()
