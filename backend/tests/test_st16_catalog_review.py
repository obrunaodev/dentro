import copy
import unittest
import importlib.util
from pathlib import Path

spec=importlib.util.spec_from_file_location('st16_catalog_review',Path(__file__).resolve().parents[2] / 'tools/st16_catalog_review.py')
review=importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def fixture():
    tables = ['source_observations', 'worker_jobs', *sorted(review.ACL_TABLES)]
    basic = {'columns': [[name, 'id', 'bigint', True, None] for name in tables],
        'functions': [['existing()', 'f', 'unchanged definition']],
        'triggers': [['worker_jobs', 'existing_trigger', 'O', 'unchanged trigger']],
        'table_acl': [[name, '{owner=arwdDxt/owner}', 'owner'] for name in tables]}
    extra = {'constraints': [['source_observations', 'source_observations_pkey', 'PRIMARY KEY (id)', True, False, False]],
        'indexes': [['source_observations_pkey', 'old index', True, True, True]],
        'function_acls': [['existing()', None, 'owner']],
        'column_acls': [[name, 'id', None] for name in tables]}
    acl = {'roles': sorted(review.APP_ROLES), 'table_privileges': [
        [name, 'owner', 'owner', 'SELECT', False] for name in tables]}
    before = {'basic': basic, 'extra': extra, 'acl': acl}
    after = copy.deepcopy(before)
    expected = {'schema_fingerprint': review.FINGERPRINT,
        'bodies': {name: 'body for ' + name for name in review.NEW_FUNCTIONS},
        'headers': {name: {'returns': 'trigger', 'security_definer': False,
            'search_path': False} for name in review.NEW_FUNCTIONS}}
    after['basic']['table_acl'].extend([name, None, 'owner'] for name in sorted(review.NEW_TABLES))
    after['basic']['columns'].extend([*key, *value] for key, value in review.NEW_COLUMNS.items())
    after['basic']['functions'].extend([name, 'f',
        'RETURNS trigger LANGUAGE plpgsql AS $function$' + body + '$function$']
        for name, body in expected['bodies'].items())
    for table, name in review.NEW_TRIGGERS:
        deferred = name in {'observation_storage_complete', 'observation_writer_commit_guard'}
        after['basic']['triggers'].append([table, name, 'O',
            'CREATE ' + ('DEFERRABLE INITIALLY DEFERRED' if deferred else 'ordinary')])
    after['extra']['constraints'].extend([*key, 'new constraint', False, False, False]
        for key in review.NEW_OLD_TABLE_CONSTRAINTS if key[1] != 'observation_writer_commit_guard')
    after['extra']['constraints'].append(['source_observations', 'observation_writer_commit_guard',
        'TRIGGER DEFERRABLE INITIALLY DEFERRED', True, True, True])
    after['extra']['function_acls'].extend([name, None, 'owner'] for name in review.NEW_FUNCTIONS)
    after['extra']['indexes'].append(['observation_snapshot_binding',
        'CREATE INDEX observation_snapshot_binding ON public.source_observations '
        'USING btree (payload_snapshot_id) WHERE (payload_snapshot_id IS NOT NULL)', True, True, True])
    after['acl']['table_privileges'].extend([name, role, 'owner', 'SELECT', False]
        for name in review.ACL_TABLES for role in review.APP_ROLES)
    return before, after, expected


class CatalogReviewTests(unittest.TestCase):
    def test_expected_additive_delta_passes(self):
        self.assertEqual(review.validate(*fixture())['errors'], [])

    def test_original_definition_trigger_column_acl_and_index_drift_rejected(self):
        cases = [
            ('basic', 'functions', 0, 2, 'changed'),
            ('basic', 'triggers', 0, 2, 'D'),
            ('basic', 'columns', 0, 2, 'integer'),
            ('extra', 'function_acls', 0, 1, '{=X/owner}'),
            ('extra', 'column_acls', 0, 2, '{role=w/owner}'),
            ('extra', 'indexes', 0, 2, False),
        ]
        for group, collection, row, column, value in cases:
            with self.subTest(collection=collection):
                before, after, expected = fixture()
                after[group][collection][row][column] = value
                self.assertFalse(review.validate(before, after, expected)['matched'])

    def test_retirement_public_or_excess_application_privilege_rejected(self):
        for role, privilege in [('PUBLIC', 'SELECT'), ('dentro_application', 'UPDATE')]:
            with self.subTest(role=role):
                before, after, expected = fixture()
                after['acl']['table_privileges'].append([
                    'ingestion_retired_jobs', role, 'owner', privilege, False])
                self.assertFalse(review.validate(before, after, expected)['matched'])

    def test_new_body_defaults_constraint_flags_and_unknown_object_rejected(self):
        for change in ('body', 'header', 'default', 'constraint', 'table', 'unknown_index'):
            with self.subTest(change=change):
                before, after, expected = fixture()
                if change == 'body': after['basic']['functions'][1][2] = 'AS $$wrong$$'
                if change == 'header':
                    after['basic']['functions'][1][2] = after['basic']['functions'][1][2].replace('RETURNS trigger', 'RETURNS integer')
                if change == 'default': after['basic']['columns'][-1][-1] = '7'
                if change == 'constraint': after['extra']['constraints'][-1][3] = False
                if change == 'table': after['basic']['table_acl'].append(['unexpected', None, 'owner'])
                if change == 'unknown_index': after['extra']['indexes'].append([
                    'unexpected', 'CREATE INDEX unexpected ON public.worker_jobs USING btree (id)', True, True, True])
                self.assertFalse(review.validate(before, after, expected)['matched'])

    def test_duplicate_snapshot_identity_rejected(self):
        before, after, expected = fixture()
        after['basic']['columns'].append(after['basic']['columns'][0])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            review.validate(before, after, expected)


if __name__ == '__main__':
    unittest.main()
