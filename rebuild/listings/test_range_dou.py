from datetime import date
import json
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.listings.range_dou import scan_day

DAY = date(2026, 3, 14)
SEED = 'https://www.gov.br/pt-br/servicos/acessar-o-diario-oficial-da-uniao'
PUBLISHER = 'https://www.in.gov.br/'
PUBLISHER_HOME = 'https://www.gov.br/imprensanacional/pt-br'
SERVICE = PUBLISHER_HOME + '/servicos/diario-oficial-da-uniao'
READER = PUBLISHER + 'leiturajornal'
TAGS = PUBLISHER + 'o/tagsRest/tags/getTags?date=' + DAY.isoformat()
ROUTES = '''
<script>return "/leiturajornal?data=" + date + "&secao=" + section;</script>
<script>const url = "https://" + currentDomain + "/o/tagsRest/tags/getTags?date=" + date;</script>
<script>var new_url = "/web/dou/-/" + urlTitle;</script>
<span id="badge-do1e" data-section="do1e"></span>
<script id="params" type="application/json">{}</script>
'''


def publication(section, slug='edital-1234', number='77-A'):
    return {'urlTitle': slug, 'title': 'Edital nº 1', 'pubDate': DAY.strftime('%d/%m/%Y'),
            'pubName': section, 'editionNumber': number, 'numberPage': '4',
            'hierarchyStr': 'Instituição Federal', 'content': 'Concurso público'}


def listing(section, flags, rows, *, returned=None, date_value=None):
    return '<script type="application/json" id="params">' + json.dumps({
        'dateUrl': date_value or DAY.strftime('%d-%m-%Y'), 'section': returned or section,
        'typeNormDay': flags, 'jsonArray': rows,
    }) + '</script>'


def fixture(flags, *, sections=None, tags=None, tag_status=200):
    calls = []
    pages = {
        SEED: (SEED, f'<a href="{PUBLISHER}">Iniciar</a>'),
        PUBLISHER: (PUBLISHER_HOME, '<a href="/imprensanacional/pt-br/servicos/diario-oficial-da-uniao">DOU</a>'),
        SERVICE: (PUBLISHER + 'servicos/diario-oficial-da-uniao',
                  '<a href="/web/guest/leiturajornal">Menu</a><a href="/leiturajornal">Leitura</a>'),
        READER: (READER, ROUTES),
    }
    sections = sections or {}

    def read(url, *, parent, limit, headers):
        calls.append((url, parent, limit))
        assert headers['Accept'].startswith('application/json' if url == TAGS else 'text/html')
        medium, status, effective = 'text/html', 200, url
        if url in pages:
            effective, body = pages[url]
        elif url == TAGS:
            medium, status = 'application/json', tag_status
            body = json.dumps({'serializable': {'jsonObject': flags if tags is None else tags}})
        else:
            parsed = urlsplit(url)
            assert parsed.path == '/leiturajornal' and parsed.scheme == 'https' and parsed.netloc == 'www.in.gov.br'
            params = parse_qs(parsed.query)
            assert params['data'] == [DAY.strftime('%d-%m-%Y')]
            section = params['secao'][0]
            body = sections.get(section, sections.get(section.upper(), listing(section.upper(), flags, [])))
            if isinstance(body, int):
                status, body = body, 'indisponível'
        return SimpleNamespace(url=effective, raw=body.encode(), status=status, headers={'content-type': medium})

    return read, calls


class RangeDouTests(unittest.TestCase):
    def test_discovers_root_and_groups_all_advertised_editions(self):
        flags = {'DO1E': True, 'DO2ESP': True}
        extra = listing('DO1E', flags,
                        [publication('DO1_EXTRA_A', 'edital-n-1/14-1001'),
                         publication('DO1_EXTRA_B', 'extrato-1002', '77-B')],
                        returned='DO1E,DO1_EXTRA_A,DO1_EXTRA_B')
        read, calls = fixture(flags, sections={
            'DO1E': extra, 'DO2ESP': listing('DO2ESP', flags, [publication('DO2ESP', 'ato-1003')]),
            'DO3': listing('DO3', flags, [publication('DO3')]),
        })
        result = scan_day(SEED, DAY, read, profile={})
        self.assertEqual(result['gaps'], [])
        self.assertEqual([call[0] for call in calls[:5]], [SEED, PUBLISHER, SERVICE, READER, TAGS])
        self.assertEqual([item['section'] for item in result['editions']], ['DO3', 'DO1_EXTRA_A', 'DO1_EXTRA_B', 'DO2ESP'])
        self.assertEqual(result['publications'][1]['url'], PUBLISHER + 'web/dou/-/edital-n-1/14-1001')
        self.assertEqual(result['publications'][1]['locator'], {'edition_number': '77-A', 'page': '4'})
        self.assertEqual(calls[-1][1], TAGS)

    def test_exact_date_empty_sections_are_distinct_from_failed_reader(self):
        read, calls = fixture({'DO1E': False})
        self.assertEqual(scan_day(READER, DAY, read, profile={}), {'editions': [], 'publications': [], 'gaps': []})
        self.assertEqual(len(calls), 5)
        read, _ = fixture({'DO1E': False}, sections={'DO1': '<html>Erro de servidor</html>'})
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual(result['gaps'][0]['section'], 'DO1')
        self.assertEqual(result['editions'], [])

    def test_retries_section_case_and_fetches_extra_after_failed_primary(self):
        flags = {'DO1E': True}
        read, calls = fixture(flags, sections={
            'do1': 502, 'DO3': 502,
            'DO1E': listing('DO1E', flags, [publication('DO1E')]),
        })
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual([gap['section'] for gap in result['gaps']], ['DO3'])
        self.assertEqual([value['section'] for value in result['publications']], ['DO1E'])
        self.assertTrue(any(url.endswith('secao=DO1') for url, _, _ in calls))

    def test_incomplete_flags_preserve_extra_discovery_and_gap(self):
        flags = {'DO1E': True}
        read, calls = fixture(flags, sections={'DO1E': listing('DO1E', flags, [publication('DO1E')])},
                              tags={'DO1E': 'true'})
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual([gap['stage'] for gap in result['gaps']], ['edition_flags'])
        self.assertEqual(len(result['publications']), 1)
        self.assertTrue(calls[-1][1].endswith('secao=do1'))

    def test_rejects_wrong_date_and_empty_advertised_section(self):
        flags = {'DO1E': True}
        read, _ = fixture(flags, sections={'DO2': listing('DO2', flags, [], date_value='15-03-2026')})
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual([gap['section'] for gap in result['gaps']], ['DO2', 'DO1E'])
        self.assertEqual(result['publications'], [])

    def test_rejects_malformed_publication_route(self):
        flags = {'DO1E': False}
        read, _ = fixture(flags, sections={'DO3': listing('DO3', flags, [publication('DO3', 'edital/../ato-1234')])})
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual([gap['section'] for gap in result['gaps']], ['DO3'])
        self.assertEqual(result['publications'], [])

    def test_rejects_ambiguous_json_and_invalid_publication_section(self):
        flags = {'DO1E': False}
        repeated = listing('DO1', flags, []).replace('"jsonArray": []', '"jsonArray": [], "jsonArray": []')
        read, _ = fixture(flags, sections={
            'DO1': repeated,
            'DO3': listing('DO3', flags, [publication(['DO3'])]),
        })
        result = scan_day(READER, DAY, read, profile={})
        self.assertEqual([gap['section'] for gap in result['gaps']], ['DO1', 'DO3'])
        self.assertEqual(result['publications'], [])


if __name__ == '__main__':
    unittest.main()
