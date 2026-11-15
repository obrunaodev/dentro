"""Prevent unaudited raw observation reads without banning reviewed metadata access."""
import ast
import json
import re
from pathlib import Path
import unittest

from app.observation_read_guard import observation_accesses, unaudited_accesses

ROOT = Path(__file__).resolve().parents[2]


class ObservationReadGuardTest(unittest.TestCase):
    def test_repository_observation_sql_matches_reviewed_boundaries(self):
        approved = json.loads((ROOT/'docs/specs/observation-read-boundaries.json').read_text())['accesses']
        found = []
        for directory in ('backend/app', 'backend/collectors', 'tools'):
            for path in sorted((ROOT/directory).rglob('*.py')):
                found.extend(observation_accesses(path.read_text(), path.relative_to(ROOT).as_posix()))
        self.assertEqual(unaudited_accesses(found, approved), [])

    def test_new_decoder_and_full_body_copy_require_review(self):
        source = """def hidden(db):
    rows=db.execute('SELECT payload FROM source_observations')
    return [json.loads(row['payload']) for row in rows]
def duplicate(db):
    return db.execute('INSERT INTO archive SELECT * FROM source_observations')
"""
        sites = observation_accesses(source, 'new.py')
        self.assertEqual(len(unaudited_accesses(sites, [])), 3)

    def test_reviewed_metadata_is_allowed_but_cannot_authorize_different_sql(self):
        metadata = "def rows(db): return db.execute(\"SELECT payload::jsonb->>'url' FROM source_observations\")"
        approved = observation_accesses(metadata, 'source.py')
        self.assertEqual(unaudited_accesses(approved, approved), [])
        raw = observation_accesses("def rows(db): return db.execute('SELECT payload FROM source_observations')", 'source.py')
        self.assertEqual(len(unaudited_accesses(raw, approved)), 1)

    def test_duplicate_sites_and_dynamic_table_copies_are_detected(self):
        source = "def rows(db):\n table='source_observations'\n return db.execute('SELECT * FROM '+table)"
        sites = observation_accesses(source, 'source.py')
        self.assertEqual(len(unaudited_accesses(sites+sites, sites)), 1)

    def test_query_variable_changes_cannot_reuse_a_metadata_approval(self):
        original = "def rows(db):\n query='SELECT id FROM source_observations'\n return db.execute(query)"
        changed = original.replace('SELECT id', 'SELECT payload')
        approved = observation_accesses(original, 'source.py')
        self.assertEqual(len(approved), 1)
        self.assertEqual(len(unaudited_accesses(observation_accesses(changed, 'source.py'), approved)), 1)

    def test_global_sql_and_global_table_copies_require_review(self):
        source = "QUERY='SELECT payload FROM source_observations'\ndef rows(db): return db.execute(QUERY)"
        self.assertEqual(len(unaudited_accesses(observation_accesses(source, 'source.py'), [])), 1)

    def test_module_level_copy_and_new_decoding_are_not_hidden(self):
        source = "db.execute('CREATE TABLE copy AS SELECT * FROM source_observations')"
        self.assertEqual(len(observation_accesses(source, 'source.py')), 1)
        original = "def rows(db): return db.execute('SELECT payload FROM source_observations')"
        changed = "def rows(db):\n rows=db.execute('SELECT payload FROM source_observations')\n return json.loads(rows.fetchone()['payload'])"
        self.assertTrue(unaudited_accesses(observation_accesses(changed, 'source.py'), observation_accesses(original, 'source.py')))

    def test_retired_generic_writer_cannot_reuse_a_raw_insert_approval(self):
        approved = json.loads((ROOT/'docs/specs/observation-read-boundaries.json').read_text())['accesses']
        source = '''class Repository:
 def _persist_source_run(self,db,run_id,item):
  return db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                    (run_id,encode_source_record(item)))
'''
        found = observation_accesses(source, 'backend/app/repository.py')
        self.assertEqual(len(unaudited_accesses(found, approved)), 1)

    def test_runtime_direct_observation_writes_belong_to_the_canonical_store(self):
        direct = re.compile(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|COPY)\s+source_observations\b', re.I)
        owners = set()
        # Legacy schema/import tooling is explicit offline input, never a runtime adapter.
        offline = {'legacy_sqlite.py', 'migrate_sqlite.py'}
        for path in (ROOT/'backend/app').rglob('*.py'):
            if path.name in offline:
                continue
            tree = ast.parse(path.read_text())
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                if call.func.attr not in ('execute', 'executemany', 'copy', 'executescript') or not call.args:
                    continue
                sql = ''.join(node.value for node in ast.walk(call.args[0])
                              if isinstance(node, ast.Constant) and isinstance(node.value, str))
                if direct.search(sql):
                    owners.add(path.name)
        self.assertEqual(owners, {'observation_storage.py'})
