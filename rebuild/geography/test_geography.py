"""Verify source boundaries and geographic identity without a database."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import unittest

from rebuild.geography.normalize import code, normalize
from rebuild.geography.source import BASE, ROOT, decode
from rebuild.core.encoding import canonical, digest


def document(path, rows):
    raw = canonical(rows)
    return {'url': BASE + path, 'retrieved_at': '2026-11-16T18:00:00+00:00',
            'sha256': digest(raw), 'body': raw.decode(), 'etag': None, 'last_modified': None}


def fixture():
    regions = [{'id': 2, 'nome': 'Nordeste', 'sigla': 'NE'}, {'id': 5, 'nome': 'Centro-Oeste', 'sigla': 'CO'}]
    states = [{'id': identity, 'nome': name, 'sigla': abbreviation, 'regiao': regions[index]}
              for identity, name, abbreviation, index in ((26, 'Pernambuco', 'PE', 0),
                  (51, 'Mato Grosso', 'MT', 1), (53, 'Distrito Federal', 'DF', 1))]
    localities, flat = [], []
    for identity, name, state in ((2605459, 'Fernando de Noronha', states[0]),
            (5101837, 'Boa Esperança do Norte', states[1]), (5300108, 'Brasília', states[2])):
        localities.append({'id': identity, 'nome': name, 'microrregiao': None,
            'regiao-imediata': {'id': int(str(state['id']) + '0001'), 'nome': 'Região imediata',
                'regiao-intermediaria': {'id': int(str(state['id']) + '01'), 'nome': 'Região intermediária', 'UF': state}}})
        flat.append({'municipio-id': identity, 'municipio-nome': name, 'UF-id': state['id'],
            'UF-nome': state['nome'], 'UF-sigla': state['sigla'], 'regiao-id': state['regiao']['id'],
            'regiao-nome': state['regiao']['nome'], 'regiao-sigla': state['regiao']['sigla']})
    documents = [document('regioes', regions), document('estados', states), document('municipios', localities),
                 document('municipios?view=nivelado', flat)]
    documents.extend(document(f'estados/{state["id"]}/municipios?view=nivelado',
                     [row for row in flat if row['UF-id'] == state['id']]) for state in states)
    return {'schema_version': 1, 'documents': documents}


def changed_capture(snapshot, change):
    result = deepcopy(snapshot)
    for item in result['documents']:
        rows = decode(item['body'].encode())
        change(item['url'].removeprefix(BASE), rows)
        raw = canonical(rows)
        item['body'], item['sha256'] = raw.decode(), digest(raw)
    return result


def renamed(snapshot, identity, name):
    def edit(path, rows):
        for row in rows:
            if path == 'municipios' and row['id'] == identity:
                row['nome'] = name
            if 'municipio-id' in row and row['municipio-id'] == identity:
                row['municipio-nome'] = name
    return changed_capture(snapshot, edit)


class GeographyTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = fixture()
        self.classification = (ROOT / 'classifications.json').read_bytes()

    def normalize(self, value):
        return normalize(value, self.classification)

    def test_stable_ids_distinct_df_and_noronha_types(self):
        result = self.normalize(self.snapshot)
        nodes = {node['geography_id']: node for node in result['nodes']}
        self.assertEqual(result['counts'], {'region': 2, 'uf': 3, 'locality': 3})
        self.assertEqual(nodes['ibge:uf:53']['kind'], 'federal_district')
        self.assertEqual(nodes['ibge:locality:5300108']['kind'], 'federal_district_locality')
        self.assertEqual(nodes['ibge:locality:5300108']['parent_id'], 'ibge:uf:53')
        self.assertEqual(nodes['ibge:locality:2605459']['kind'], 'state_district')
        self.assertEqual(nodes['ibge:locality:5101837']['kind'], 'municipality')
        after = self.normalize(renamed(self.snapshot, 5300108, 'Renamed statistical locality'))
        self.assertEqual([node['geography_id'] for node in result['nodes']], [node['geography_id'] for node in after['nodes']])
        self.assertNotEqual(result['snapshot_digest'], after['snapshot_digest'])

    def test_numeric_string_normalization_rejects_bool(self):
        self.assertEqual(code('00053', 2), '53')
        for value in (True, False, -53, 53.0, '53.0', '+53', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                code(value, 2)

    def test_retrieval_time_does_not_change_snapshot_identity(self):
        changed = deepcopy(self.snapshot)
        for item in changed['documents']:
            item['retrieved_at'] = '2026-11-16T18:01:00+00:00'
        self.assertEqual(self.normalize(self.snapshot)['snapshot_digest'], self.normalize(changed)['snapshot_digest'])

    def test_future_and_overlong_capture_intervals_rejected(self):
        future = deepcopy(self.snapshot)
        future['documents'][0]['retrieved_at'] = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        overlong = deepcopy(self.snapshot)
        overlong['documents'][-1]['retrieved_at'] = '2026-11-16T18:10:00+00:00'
        for value in (future, overlong):
            with self.assertRaises(ValueError):
                self.normalize(value)

    def test_missing_optional_analytical_hierarchies_remain_null(self):
        changed = changed_capture(self.snapshot, lambda path, rows: [row.update({'regiao-imediata': None}) for row in rows] if path == 'municipios' else None)
        self.assertEqual(self.normalize(changed)['counts']['locality'], 3)

    def test_malformed_duplicate_and_partial_source_data(self):
        mutations = [
            lambda path, rows: rows.pop() if path == 'municipios' else None,
            lambda path, rows: rows.append(deepcopy(rows[0])) if path == 'municipios' else None,
            lambda path, rows: rows.clear() if path == 'estados/53/municipios?view=nivelado' else None,
            lambda path, rows: rows[0].update({'municipio-id': True}) if path == 'municipios?view=nivelado' else None,
            lambda path, rows: rows[0].update({'UF-id': 53}) if path == 'municipios?view=nivelado' else None,
            lambda path, rows: rows[0].update({'nome': None}) if path == 'municipios' else None,
            lambda path, rows: rows[0]['regiao-imediata']['regiao-intermediaria']['UF'].update({'id': 53}) if path == 'municipios' else None,
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.normalize(changed_capture(self.snapshot, mutation))

    def test_provenance_and_source_set_boundaries(self):
        variants = []
        for field, value in (('sha256', '0' * 64), ('url', 'https://example.com/municipios'),
                             ('retrieved_at', None), ('retrieved_at', '2026-11-16T18:00:00'), ('etag', {})):
            changed = deepcopy(self.snapshot)
            changed['documents'][0][field] = value
            variants.append(changed)
        missing = deepcopy(self.snapshot)
        missing['documents'].pop()
        variants.append(missing)
        duplicate = deepcopy(self.snapshot)
        duplicate['documents'].append(duplicate['documents'][0])
        variants.append(duplicate)
        for index, value in enumerate(variants):
            with self.subTest(variant=index), self.assertRaises(ValueError):
                self.normalize(value)

    def test_json_ambiguity_rejected(self):
        for raw in (b'{"id": 1, "id": 2}', b'{"id":NaN}', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises((ValueError, UnicodeError)):
                decode(raw)

    def test_classification_change_preserves_identity(self):
        changed = json.loads(self.classification)
        changed['exceptions'][-1]['kind'] = 'federal_district_locality'
        before = self.normalize(self.snapshot)
        after = normalize(self.snapshot, canonical(changed))
        self.assertEqual([node['geography_id'] for node in before['nodes']], [node['geography_id'] for node in after['nodes']])
        self.assertNotEqual(before['snapshot_digest'], after['snapshot_digest'])


if __name__ == '__main__':
    unittest.main()
