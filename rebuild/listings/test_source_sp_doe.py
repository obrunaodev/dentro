"""Verify DOESP's exact issuer evidence, daily routing, and shared listing cache."""

from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from rebuild.listings import date_range, source_sp_doe as source
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from tools.seed_sp_doe_publishers import collect


DAY = date(2026, 11, 24)
LISTING = source.listing_url(DAY)
CITY = 'Campos do Jordão'
CITY_ID = '47915b19-8259-4a36-8a98-0d2db01a1000'
HOSTS = ['www.doe.sp.gov.br', 'do-api-web-search.doe.sp.gov.br']


def _row(branch):
    prefix, ending = {'executive': ('Prefeitura Municipal', '0123'), 'legislative': ('Câmara Municipal', '4567')}[branch]
    issuer = f'{prefix} de {CITY}'
    return {'isLegacy': False, 'id': '77715b19-8259-4a36-8a98-0d2db01a' + ending,
            'secondLevelSectionId': CITY_ID, 'thirdLevelSectionId': '65515b19-8259-4a36-8a98-0d2db01a' + ending,
            'date': str(DAY) + 'T01:03:29.2323579', 'title': 'Edital de concurso público',
            'slug': f'municipios/campos-do-jordao/edital-{ending}', 'excerpt': 'Convocação',
            'hierarchy': f'Municípios > Atos Municipais > {CITY} > {issuer}'}


def _original(row):
    return {'id': row['id'], 'journalId': source.JOURNAL, 'journal': 'Municípios',
            'firstLevelSectionId': source.SECTION, 'firstLevelSectionName': 'Atos Municipais',
            'secondLevelSectionId': CITY_ID, 'secondLevelSectionName': CITY,
            'sectionId': row['thirdLevelSectionId'], 'section': row['hierarchy'].split(' > ')[-1],
            'slug': row['slug'], 'title': row['title'], 'date': str(DAY), 'authCode': '2026.11.23.3.1.1.1.9.1234567',
            'content': '<p>O edital de concurso público poderá ser consultado na sede da instituição.</p>'}


def _json(url, data):
    return Response(url, json.dumps(data).encode(), 200, {'content-type': 'application/json'})


def _summary(rows, pages=1):
    return _json(LISTING, {'pages': pages, 'pageSize': 10, 'publications': rows})


class OfficialSpDoeTest(unittest.TestCase):
    def test_summary_requires_all_pages_and_one_publication_date(self):
        row = _row('executive')
        cases = [{**row, 'date': '2026-11-23T01:03:29'}, {**row, 'slug': 'https://example.org/edital'}]
        for invalid in cases:
            with self.assertRaises(ValueError):
                source.listing(DAY, _summary([invalid]))
        for rows, pages in (([row], 2), ([row, row], 1)):
            with self.assertRaises(ValueError):
                source.listing(DAY, _summary(rows, pages))
        self.assertEqual(source.listing(DAY, _summary([], 0)), [])

    def test_original_requires_the_same_city_power_issuer_id_and_date(self):
        row = _row('legislative')
        act, = source.listing(DAY, _summary([row]))
        original = _original(row)
        for changes in ({'section': f'Prefeitura Municipal de {CITY}'}, {'sectionId': CITY_ID},
                        {'secondLevelSectionName': 'Campos Novos Paulista'}, {'date': '2026-11-23'},
                        {'content': '<script>Esse texto está oculto.</script>'}, {'authCode': '.............'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                source.original(act, _json(act.url, {**original, **changes}))
        self.assertIn('edital de concurso público', source.original(act, _json(act.url, original))[1])

    def test_nested_or_wrong_city_labels_never_establish_power(self):
        row = _row('executive')
        nested = {**row, 'hierarchy': row['hierarchy'] + ' > Consórcio Intermunicipal'}
        unknown = {**row, 'hierarchy': f'Municípios > Atos Municipais > {CITY} > Prefeitura Municipal de Franca'}
        for invalid in (nested, unknown):
            act, = source.listing(DAY, _summary([invalid]))
            self.assertIsNone(act.branch)

    def test_live_shape_fanout_reuses_roster_without_cross_issuer_credit(self):
        rows = [_row('executive'), _row('legislative')]
        responses = {source.ROOT: Response(source.ROOT, 'Diário Oficial do Estado de São Paulo'.encode(), 200,
                                          {'content-type': 'text/html'}), LISTING: _summary(rows)}
        responses.update({f"{source.API}/v2/publications/{row['id']}": _json(
            f"{source.API}/v2/publications/{row['id']}", _original(row)) for row in rows})

        def official(url, *args, **kwargs):
            return responses[url]

        def fetch_class(*args, **kwargs):
            return OfficialFetch(*args, **kwargs, network=official)

        with TemporaryDirectory() as folder:
            deadline = time.monotonic() + 20
            for index, branch in enumerate(('executive', 'legislative')):
                entity = {'city': CITY, 'branch': branch, 'issuer_id': rows[index]['thirdLevelSectionId']}
                scope = f'municipal:{branch}:35:3509700'
                root = {'id': f'sp-doe-{branch}', 'scope': scope, 'kind': 'publication_directory', 'branch': branch}
                profile = {'adapter': 'portal', 'protocol': source.PROTOCOL, 'hosts': HOSTS, 'entity': entity}
                window = (DAY - timedelta(days=2), DAY)
                result = date_range.observe((root, source.ROOT, profile, DAY), window, Path(folder), {}, deadline,
                                            fetch_class=fetch_class)
                self.assertEqual((result['state'], result['window']), ('checked', [str(DAY)] * 2))
                self.assertEqual([doc['url'] for doc in result['publications']],
                                 [f"{source.API}/v2/publications/{rows[index]['id']}"])
                self.assertEqual([(r['parent'], r['cached']) for r in result['requests']],
                                 [(None, bool(index)), (source.ROOT, bool(index)), (LISTING, False)])

    def test_batch_verifies_exact_scope_from_geography_without_example_acts(self):
        row = _row('executive')
        original_url = source.API + '/v2/publications/' + row['id']
        entries = [{'name': CITY, 'ibge_id': '3509700', 'uf': 'SP'},
                   {'name': 'Outro', 'ibge_id': '1111111', 'uf': 'RO'}]
        responses = {LISTING: _summary([row]), original_url: _json(original_url, _original(row))}

        def fetch(url, deadline):
            return responses[url]

        with TemporaryDirectory() as folder:
            result = collect(entries, DAY, 1, Path(folder), time.monotonic() + 20, fetch)
            scope, = result['scopes']
            proof = result['scopes'][scope]
            self.assertEqual((scope, proof['listing_url'], proof['original_url']),
                             ('municipal:executive:35:3509700', LISTING, original_url))
            self.assertTrue((Path(folder) / proof['original_sha256']).is_file())
            self.assertEqual([r['recruitment_mention'] for r in result['recruitment_leads']], [True])
            del responses[original_url]
            followup = collect(entries, DAY, 1, Path(folder), time.monotonic() + 20, fetch,
                               excluded_scopes={scope})
            self.assertEqual((followup['scopes'], followup['recruitment_leads']), ({}, []))


if __name__ == '__main__':
    unittest.main()
