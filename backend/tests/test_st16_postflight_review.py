import copy
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import st16_postflight_review as review
from test_st16_catalog_review import fixture as catalog_fixture


def fixture():
    catalog_before, catalog_after, release = catalog_fixture()
    hashes = {key: '1' * 64 for key in review.JSON_INPUTS | review.RAW_INPUTS}
    hashes['manifest'] = review.MANIFEST
    common = {'system_identifier': review.SYSTEM_ID, 'manifest_sha256': review.MANIFEST}
    names = {'source_observations', 'application_schema_state', 'worker_jobs', 'ingestion_schema_versions'}
    names.update('table%03d' % i for i in range(168))
    before = {**common, 'tables': {name: {'fingerprint': {'rows': 3}} for name in names}}
    before['observation_origins'] = {'rows': review.ROWS, 'missing_runs': 0}
    selected = names - {'source_observations', 'application_schema_state'}
    metadata = {key: True for key in ('old_versions_preserved', 'version_set_matches', 'schema_state_matches',
        'sequences_match', 'witness_matches', 'old_columns_preserved', 'old_triggers_preserved')}
    metadata.update(old_functions_changed=[], removed_tables=[], old_table_acls_changed=[],
        new_tables=sorted(review.catalog_review.NEW_TABLES), storage_control=['inline_only', 0, None],
        new_table_rows={name: int(name == 'observation_storage_control') for name in review.catalog_review.NEW_TABLES})
    tables = {**common, 'tables_complete': True, 'tables': {
        name: {'matches': True, 'rows': 3} for name in selected}, 'metadata': metadata, 'worker_job_nonnull_epoch': 0,
        'schema_result_sha256': hashes['schema'], 'before_sha256': hashes['before_tables'],
        'metadata_before_sha256': hashes['metadata_before'], 'catalog_before_sha256': hashes['catalog_before_basic'],
        'catalog_query_sha256': hashes['catalog_query'], 'script_sha256': hashes['tables_script']}
    ranges, deficit = [], 4389752 - review.ROWS
    for lo in range(1, 4389753, 10000):
        hi = min(lo + 9999, 4389752)
        count = hi - lo + 1 - min(deficit, hi - lo + 1)
        deficit -= min(deficit, hi - lo + 1)
        value = {'rows': count, 'sha256_sum_mod_2_256': '0' * 64, 'sha256_xor': '0' * 64}
        ranges.append({'lower_inclusive': lo, 'upper_inclusive': hi, 'values': value,
            'origin': {**value, 'missing_runs': 0}})
    original_ranges = {**common, 'complete': True, 'ranges': ranges, 'bounds': {
        'min': 1, 'max': 4389752, 'count': review.ROWS}, 'types': [['id', 'bigint'], ['run_id', 'bigint'], ['payload', 'text']],
        'range_width': 10000, 'value_protocol': 'PostgreSQL 16 sha256(record_send(ROW(id,run_id,payload))) for original typed columns; sum modulo 2^256 and XOR',
        'origin_protocol': 'origin protocol', 'values': review.combined([r['values'] for r in ranges]),
        'origin': review.combined([r['origin'] for r in ranges], True)}
    after_ranges = copy.deepcopy(original_ranges)
    after_ranges.update(before_sha256=hashes['before_ranges'], schema_result_sha256=hashes['schema'],
        script_sha256=hashes['ranges_script'])
    for item in after_ranges['ranges']:
        item['unexpected_defaults'] = 0
    private = {**common, 'scope': 'private_user_owned_rows_only', 'complete': True,
        'private_state': {name: {'rows': 1, 'sha256': 'a' * 64} for name in review.PRIVATE_GROUPS}}
    docs = {'schema': {**common, 'committed': True, 'schema_max': 67},
        'before_tables': before, 'tables': tables, 'before_ranges': original_ranges, 'ranges': after_ranges,
        'metadata_before': {}, 'private_before': private, 'private_after': copy.deepcopy(private),
        'private_comparison': {'matched': True, 'groups': 7, 'differences': [],
            'before_sha256': hashes['private_before'], 'after_sha256': hashes['private_after']},
        'catalog': {'matched': True, 'errors': []}, 'release_functions': release,
        'preddl': {'identity': review.SYSTEM_ID, 'manifest_sha256': review.MANIFEST,
            'integrity': {'complete': True, 'passed': 827, 'expected': 827, 'pending': 0,
                'errors': [], 'non_btree_indexes': 0, 'orphan_toast': 0},
            'inputs': {'baseline': hashes['before_tables'], 'ranges': hashes['before_ranges']}}}
    docs.update({'catalog_before_' + k: v for k, v in catalog_before.items()})
    docs.update({'catalog_after_' + k: v for k, v in catalog_after.items()})
    return docs, hashes


class PostflightReviewTests(unittest.TestCase):
    def test_all_components_complete(self):
        self.assertEqual(review.validate(*fixture())['errors'], [])

    def test_each_missing_input_prevents_completion(self):
        for key in review.JSON_INPUTS:
            docs, hashes = fixture()
            del docs[key]
            self.assertFalse(review.validate(docs, hashes)['complete'], key)
        docs, hashes = fixture()
        docs['schema'] = None
        self.assertFalse(review.validate(docs, hashes)['complete'])

    def test_partial_range_and_table_flags_cannot_claim_completion(self):
        for change in ('range', 'table', 'false_match', 'range_default', 'job_default', 'metadata', 'binding', 'integrity'):
            with self.subTest(change=change):
                docs, hashes = fixture()
                if change == 'range': del docs['ranges']['ranges'][0]['origin']
                if change == 'table': docs['tables']['tables'].pop('worker_jobs')
                if change == 'false_match': docs['tables']['tables']['worker_jobs']['matches'] = False
                if change == 'range_default': docs['ranges']['ranges'][0]['unexpected_defaults'] = 1
                if change == 'job_default': docs['tables']['worker_job_nonnull_epoch'] = 1
                if change == 'metadata': docs['tables']['metadata']['sequences_match'] = False
                if change == 'binding': docs['tables']['before_sha256'] = 'bad'
                if change == 'integrity': docs['preddl']['integrity']['passed'] = 826
                self.assertFalse(review.validate(docs, hashes)['complete'])
        docs, hashes = fixture()
        docs['ranges']['complete'] = False
        del docs['ranges']['ranges'][-1]['values']
        result = review.validate(docs, hashes)
        self.assertFalse(any('changed' in error or 'Malformed' in error for error in result['errors']))
        self.assertEqual(result['range_progress']['values'], 438)
        docs, hashes = fixture()
        docs['ranges']['complete'] = False
        del docs['ranges']['values']
        del docs['ranges']['origin']
        result = review.validate(docs, hashes)
        self.assertFalse(result['complete'])
        self.assertFalse(any('inconsistent' in error for error in result['errors']))

    def test_changed_private_catalog_control_and_new_rows_fail(self):
        for change in ('private', 'catalog', 'control', 'new_rows', 'range_digest'):
            with self.subTest(change=change):
                docs, hashes = fixture()
                if change == 'private': docs['private_after']['private_state']['users.id']['rows'] = 2
                if change == 'catalog': docs['catalog_after_extra']['indexes'][0][2] = False
                if change == 'control': docs['tables']['metadata']['storage_control'][0] = 'mixed'
                if change == 'new_rows': docs['tables']['metadata']['new_table_rows']['observation_text_blobs'] = 1
                if change == 'range_digest': docs['ranges']['values']['sha256_xor'] = 'a' * 64
                self.assertFalse(review.validate(docs, hashes)['complete'])


if __name__ == '__main__':
    unittest.main()
