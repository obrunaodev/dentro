"""Regressions for shared editions that carry distinct municipal powers."""

from collections import Counter
from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless

from rebuild.listings.range_dom_es import scan
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.source_dom_es import ORIGIN, ROOT, editions, original, qualify, witnesses
from tools.seed_dom_es_publishers import collect, record


DAY = date(2026, 4, 29)


def folder(label, children):
    return f'<li><span class="folder">{label}</span><ul>{children}</ul></li>'


def row(branch, name, act):
    link = (f'<li><a class="linkMateria" identificador="{act}" data-materia-id="{act}"'
            f' pagina="2" data-protocolo="{act}1">Extrato</a></li>')
    return folder(branch, folder(name, folder('Edital', link)))


class Publisher:
    def __init__(self):
        self.calls = Counter()
        self.override = {}

    def fetch(self, url, _):
        self.calls[url] += 1
        if 'edicoes_from_data' in url:
            items = [{'id': n, 'data': '29/04/2026', 'tipo_edicao_nome': 'DOM - AMUNES',
                      'paginas': 4} for n in (71, 72)]
            value = json.dumps({'data': DAY.isoformat(), 'erro': False, 'itens': items})
        elif 'view_html_diario' in url:
            body = row('Câmaras', 'Lago', 31) if url.endswith('/71') else row('Prefeituras', 'Lago', 32)
            value = '<ul id="tree">' + folder('Atos', body + row('Consórcios', 'Lago', 33)) + '</ul>'
        elif 'publicacoes_ver_info' in url:
            act, edition = url.removesuffix('.json').split('/')[-2:]
            branch = 'Câmaras' if act == '31' else 'Prefeituras'
            value = json.dumps({'categoria_completa': f' > Atos > {branch} > Lago > Edital',
                                'protocolo': int(act+'1'), 'pagina_inicial': 2, 'data': '29/04/2026',
                                'titulo': 'Extrato edital', 'url': ORIGIN +
                                f'/portal/visualizacoes/html/{edition}/#e:{edition}/#m:{act}', **self.override})
        else:
            value = '<body>O órgão torna pública a íntegra do seu edital para consulta da população.</body>'
        return Response(url, value.encode(), 200, {})


class DOMESTests(TestCase):
    def setUp(self):
        folder_ = TemporaryDirectory()
        self.addCleanup(folder_.cleanup)
        self.path = Path(folder_.name)
        self.host = Publisher()

    def test_single_calendar_fetch_for_both_powers_including_extra(self):
        towns = [{'name': 'Lago', 'ibge_id': '3200001', 'uf': 'ES'},
                 {'name': 'Lago', 'ibge_id': '3500001', 'uf': 'SP'}]
        proofs, issues = collect(towns, DAY, 1, self.path, float('inf'), self.host.fetch)
        self.assertEqual(issues, {})
        self.assertEqual({scope: p['act'] for scope, p in proofs.items()},
                         {'municipal:executive:32:3200001': '32', 'municipal:legislative:32:3200001': '31'})
        self.assertEqual(sum(n for u, n in self.host.calls.items() if 'edicoes_from_data' in u), 1)
        self.assertTrue(all((self.path / p['original_sha256']).is_file() for p in proofs.values()))

    def test_bad_metadata_does_not_grant_a_scope(self):
        one = next(witnesses(DAY, self.path, 1, self.host.fetch))
        for fields in ({'categoria_completa': '> Atos > Prefeituras > Lago > Edital'},
                       {'categoria_completa': '> Atos > Câmaras > Lagoa > Edital'},
                       {'protocolo': 9999}, {'pagina_inicial': 3}, {'data': '30/04/2026'}):
            with self.subTest(fields=fields):
                self.host.override = fields
                with self.assertRaisesRegex(ValueError, 'identity_unverified'):
                    original(one, self.path, 1, self.host.fetch)

    def test_blank_original_is_withheld(self):
        def fetch(url, deadline):
            if 'publicacoes_ver_conteudo' in url:
                return Response(url, b'<body><script>var bogus = 1;</script></body>', 200, {})
            return self.host.fetch(url, deadline)

        with self.assertRaisesRegex(ValueError, 'named_original_unavailable'):
            qualify({'branch': 'legislative', 'city': 'Lago', 'edition_day': DAY.isoformat()},
                    DAY, self.path, 1, fetch)

    def test_explicit_nonpublication_is_distinct_from_a_broken_index(self):
        def read(url, deadline):
            return Response(url, json.dumps(result).encode(), 200, {})
        result = {'erro': True, 'data': DAY.isoformat(), 'itens': [], 'msg': 'Edição não existente!'}
        self.assertEqual(list(editions(DAY, self.path, 1, read)), [])
        result['msg'] = 'Serviço indisponível'
        with self.assertRaisesRegex(ValueError, 'calendar_day_unverified'):
            list(editions(DAY, self.path, 1, read))

    def test_shared_cache_keeps_issuer_results_and_evidence_separate(self):
        def network(url, method, body, headers, limit, deadline):
            return self.host.fetch(url, deadline)
        for branch, act in (('executive', '32'), ('legislative', '31')):
            profile = {'hosts': ['ioes.dio.es.gov.br'], 'entity': {'branch': branch, 'city': 'Lago'}}
            deadline = monotonic() + 10
            fetch = OfficialFetch(ROOT, profile, self.path, deadline, network=network)
            result = scan(ROOT, DAY, fetch, profile, deadline)
            self.assertEqual([], result['gaps'])
            self.assertEqual(len(result['original_documents']), 1)
            self.assertIn('/' + act + '/', result['original_documents'][0]['url'])
            shared = [r for r in fetch.receipts if '/view_html_diario/' in r['url']]
            self.assertEqual(len(shared), 2)
            self.assertTrue(all('/edicoes_from_data/' in r['parent'] for r in shared))
            self.assertEqual({r['cached'] for r in shared}, {branch == 'legislative'})
        self.assertTrue(all(count == 1 for count in self.host.calls.values()))

    @skipUnless(os.environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_fresh_verification_on_another_day_preserves_both_observations(self):
        import psycopg
        rows, _ = collect([{'name':'Lago','ibge_id':'3200102','uf':'ES'}],
                          DAY, 1, self.path, float('inf'), self.host.fetch)
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection:
            with connection.transaction(force_rollback=True):
                self.assertEqual(record(connection, rows, DAY), 2)
                self.assertEqual(record(connection, rows, DAY), 0)
                self.assertEqual(record(connection, rows, DAY + timedelta(days=1)), 2)
