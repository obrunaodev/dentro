"""Derive ST16 postflight completion from sealed, independently checked evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import re

import st16_catalog_review as catalog_review

SYSTEM_ID = '7703332848834527266'
MANIFEST = 'ea73473e904b8ff64da1302e7f4021f4eb214e0fe965588f092124724dcf9379'
ROWS = 4314966
RANGES = 439
PRIVATE_GROUPS = set('''users.id collection_refresh_requests.user_id documents.user_id saved.user_id
sessions.user_id user_collection_sources.user_id user_region_preferences.user_id'''.split())
RAW_INPUTS = {'manifest', 'tables_script', 'ranges_script', 'catalog_query'}
JSON_INPUTS = {'schema', 'before_tables', 'tables', 'before_ranges', 'ranges', 'metadata_before',
    'private_before', 'private_after', 'private_comparison', 'catalog', 'release_functions', 'preddl',
    'catalog_before_basic', 'catalog_before_extra', 'catalog_before_acl',
    'catalog_after_basic', 'catalog_after_extra', 'catalog_after_acl'}


def identity(document, label, errors):
    if document.get('system_identifier') != SYSTEM_ID or document.get('manifest_sha256') != MANIFEST:
        errors.append(label + ' identity mismatch')


def bindings(document, expected, label, errors):
    for key, value in expected.items():
        if document.get(key) != value:
            errors.append(label + ' binding mismatch: ' + key)


def check_tables(docs, hashes, errors):
    before, after = docs['before_tables'], docs['tables']
    identity(before, 'before tables', errors)
    identity(after, 'post tables', errors)
    bindings(after, {'schema_result_sha256': hashes['schema'], 'before_sha256': hashes['before_tables'],
        'metadata_before_sha256': hashes['metadata_before'], 'catalog_before_sha256': hashes['catalog_before_basic'],
        'catalog_query_sha256': hashes['catalog_query'], 'script_sha256': hashes['tables_script']}, 'post tables', errors)
    selected = set(before.get('tables', {})) - {'source_observations', 'application_schema_state'}
    checked = after.get('tables', {})
    if len(before.get('tables', {})) != 172 or len(selected) != 170 or set(checked) != selected:
        errors.append('Exactly 170 original-column table comparisons are required')
    if after.get('tables_complete') is not True:
        errors.append('Post-table component remains incomplete')
    for name in selected:
        expected = before['tables'][name].get('fingerprint')
        actual = checked.get(name, {})
        if not expected or actual.get('matches') is not True or actual.get('rows') != expected['rows']:
            errors.append('Original table projection unverified or changed: ' + name)
    if after.get('worker_job_nonnull_epoch') != 0:
        errors.append('Worker job epoch defaults are unverified or non-null')
    origin = before.get('observation_origins', {})
    if origin.get('rows') != ROWS or origin.get('missing_runs') != 0:
        errors.append('Independent whole-table origin baseline is incomplete')


def check_metadata(docs, errors):
    meta = docs['tables'].get('metadata', {})
    for key in ('old_versions_preserved', 'version_set_matches', 'schema_state_matches',
                'sequences_match', 'witness_matches', 'old_columns_preserved', 'old_triggers_preserved'):
        if meta.get(key) is not True:
            errors.append('Post-schema metadata unverified: ' + key)
    if meta.get('old_functions_changed') != [] or meta.get('removed_tables') != []:
        errors.append('Original functions or tables changed')
    if not set(meta.get('old_table_acls_changed', [])) <= catalog_review.ACL_TABLES:
        errors.append('Unexpected original table ACL changes')
    if set(meta.get('new_tables', [])) != catalog_review.NEW_TABLES:
        errors.append('Expected 22 new tables are not verified')
    counts = meta.get('new_table_rows', {})
    if set(counts) != catalog_review.NEW_TABLES or any(
            count != (1 if name == 'observation_storage_control' else 0)
            for name, count in counts.items()):
        errors.append('New tables must be empty except the one storage-control row')
    if meta.get('storage_control') != ['inline_only', 0, None]:
        errors.append('Storage control must remain inline-only at revision zero')


def combined(parts, origin=False):
    count = total = xor = missing = 0
    for part in parts:
        if (type(part.get('rows')) is not int or part['rows'] < 0 or
            any(not isinstance(part.get(key), str) or not re.fullmatch('[0-9a-f]{64}', part[key])
                for key in ('sha256_sum_mod_2_256', 'sha256_xor'))):
            raise ValueError('Malformed range fingerprint')
        count += part['rows']
        total = (total + int(part['sha256_sum_mod_2_256'], 16)) % (1 << 256)
        xor ^= int(part['sha256_xor'], 16)
        if origin:
            if type(part.get('missing_runs')) is not int or not 0 <= part['missing_runs'] <= part['rows']:
                raise ValueError('Malformed missing-run count')
            missing += part['missing_runs']
    result = {'rows': count, 'sha256_sum_mod_2_256': f'{total:064x}', 'sha256_xor': f'{xor:064x}'}
    if origin:
        result['missing_runs'] = missing
    return result


def check_ranges(docs, hashes, errors):
    before, after = docs['before_ranges'], docs['ranges']
    for document, label in ((before, 'before ranges'), (after, 'post ranges')):
        identity(document, label, errors)
        if document.get('complete') is not True:
            errors.append(label + ' component remains incomplete')
    bindings(after, {'before_sha256': hashes['before_ranges'], 'schema_result_sha256': hashes['schema'],
        'script_sha256': hashes['ranges_script']}, 'post ranges', errors)
    for key in ('bounds', 'types', 'value_protocol', 'origin_protocol', 'range_width'):
        if after.get(key) != before.get(key):
            errors.append('Post-range protocol or bounds changed: ' + key)
    if before.get('value_protocol') != ('PostgreSQL 16 sha256(record_send(ROW(id,run_id,payload))) '
            'for original typed columns; sum modulo 2^256 and XOR'):
        errors.append('Observation value protocol differs from qualified proof')
    if (before.get('types') != [['id', 'bigint'], ['run_id', 'bigint'], ['payload', 'text']]
            or before.get('bounds') != {'min': 1, 'max': 4389752, 'count': ROWS}
            or before.get('range_width') != 10000):
        errors.append('Original typed record or frozen ID bounds differ')
    old, new = before.get('ranges', []), after.get('ranges', [])
    if len(old) != RANGES or len(new) != RANGES or before.get('bounds', {}).get('count') != ROWS:
        errors.append('All 439 ranges and 4,314,966 observations are required')
        return
    next_id = before['bounds']['min']
    for previous, current in zip(old, new):
        lo, hi = previous['lower_inclusive'], previous['upper_inclusive']
        if lo != next_id or hi < lo or (lo, hi) != (current.get('lower_inclusive'), current.get('upper_inclusive')):
            errors.append('Range partition changed, overlaps or has a gap')
        next_id = hi + 1
        for key in ('values', 'origin'):
            if key not in current:
                errors.append('Post-range ' + key + ' fingerprints remain incomplete')
            elif current[key] != previous.get(key):
                errors.append('Original observation ' + key + ' changed in a range')
        if (type(previous.get('values', {}).get('rows')) is not int
                or not 0 <= previous['values']['rows'] <= hi - lo + 1
                or previous.get('origin', {}).get('rows') != previous['values']['rows']):
            errors.append('Range count violates its primary-key ID bounds')
        if 'unexpected_defaults' not in current:
            errors.append('Post-range storage defaults remain incomplete')
        elif current['unexpected_defaults'] != 0:
            errors.append('Observation storage defaults changed')
    if next_id != before['bounds']['max'] + 1:
        errors.append('Range partition does not reach the frozen ceiling')
    for document in (before, after):
        for key in ('values', 'origin'):
            if key not in document or not all(key in part for part in document['ranges']):
                errors.append('Range ' + key + ' aggregate remains incomplete')
                continue
            aggregate = combined([part[key] for part in document['ranges']], key == 'origin')
            if aggregate != document.get(key) or aggregate['rows'] != ROWS:
                errors.append('Range aggregate digest or row count is inconsistent')
            if key == 'origin' and aggregate['missing_runs'] != 0:
                errors.append('Observation origins have missing source runs')


def check_private(docs, hashes, errors):
    before, after, result = (docs[key] for key in ('private_before', 'private_after', 'private_comparison'))
    for document, label in ((before, 'before private'), (after, 'post private')):
        identity(document, label, errors)
        if (document.get('scope') != 'private_user_owned_rows_only' or document.get('complete') is not True
                or set(document.get('private_state', {})) != PRIVATE_GROUPS):
            errors.append(label + ' must cover all seven current-user ownership groups')
    if before.get('private_state') != after.get('private_state'):
        errors.append('Private row fingerprints changed')
    if result.get('matched') is not True or result.get('groups') != 7 or result.get('differences') != []:
        errors.append('Direct private-state comparison is incomplete or mismatched')
    bindings(result, {'before_sha256': hashes['private_before'], 'after_sha256': hashes['private_after']},
        'private comparison', errors)


def validate(docs, hashes):
    """Keep completion false unless every required component is present and matches."""
    missing = sorted((JSON_INPUTS - set(docs)) | ((JSON_INPUTS | RAW_INPUTS) - set(hashes)))
    if missing:
        return {'complete': False, 'errors': ['Missing evidence: ' + key for key in missing]}
    malformed = sorted(key for key in JSON_INPUTS if not isinstance(docs[key], dict))
    if malformed:
        return {'complete': False, 'errors': ['Malformed JSON evidence: ' + key for key in malformed]}
    errors = []
    if hashes['manifest'] != MANIFEST:
        errors.append('Cold-clone manifest identity differs')
    identity(docs['schema'], 'schema result', errors)
    if docs['schema'].get('committed') is not True or docs['schema'].get('schema_max') != 67:
        errors.append('Schema 67 commit remains unverified')
    preddl = docs['preddl']
    integrity = preddl.get('integrity', {})
    if (preddl.get('identity') != SYSTEM_ID or preddl.get('manifest_sha256') != MANIFEST
            or integrity.get('complete') is not True or integrity.get('passed') != 827
            or integrity.get('expected') != 827 or integrity.get('pending') != 0
            or integrity.get('errors') != [] or integrity.get('non_btree_indexes') != 0
            or integrity.get('orphan_toast') != 0):
        errors.append('Complete pre-DDL integrity proof is missing')
    if (preddl.get('inputs', {}).get('baseline') != hashes['before_tables']
            or preddl.get('inputs', {}).get('ranges') != hashes['before_ranges']):
        errors.append('Pre-DDL baseline or range hash binding differs')
    try:
        check_tables(docs, hashes, errors)
        check_metadata(docs, errors)
        check_ranges(docs, hashes, errors)
        check_private(docs, hashes, errors)
        before = {key: docs['catalog_before_' + key] for key in ('basic', 'extra', 'acl')}
        after = {key: docs['catalog_after_' + key] for key in ('basic', 'extra', 'acl')}
        catalog = catalog_review.validate(before, after, docs['release_functions'])
        if not catalog['matched'] or docs['catalog'].get('matched') is not True or docs['catalog'].get('errors') != []:
            errors.append('Independent catalog comparison is not complete')
            errors.extend(catalog['errors'])
    except (KeyError, TypeError, ValueError) as exc:
        errors.append('Malformed or incomplete evidence: ' + str(exc))
    result = {'complete': not errors, 'errors': sorted(set(errors)), 'inputs': dict(sorted(hashes.items())),
        'system_identifier': SYSTEM_ID, 'manifest_sha256': MANIFEST,
        'scope': 'ST16 post-schema preservation; clean-stop and original-source preservation are separate'}
    parts = docs['ranges'].get('ranges')
    if isinstance(parts, list) and all(isinstance(part, dict) for part in parts):
        result['range_progress'] = {'total': len(parts),
            'values': sum('values' in part for part in parts),
            'origins': sum('origin' in part for part in parts),
            'defaults': sum('unexpected_defaults' in part for part in parts)}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('inputs', help='JSON mapping evidence names to file paths')
    args = parser.parse_args()
    paths = json.loads(Path(args.inputs).read_text())
    docs, hashes, load_errors = {}, {}, []
    for key in sorted(JSON_INPUTS | RAW_INPUTS):
        try:
            data = Path(paths[key]).read_bytes()
            hashes[key] = hashlib.sha256(data).hexdigest()
            if key in JSON_INPUTS:
                docs[key] = json.loads(data)
        except (KeyError, TypeError, OSError, ValueError) as exc:
            load_errors.append('Cannot read ' + key + ': ' + type(exc).__name__)
    result = validate(docs, hashes)
    if load_errors:
        result['complete'] = False
        result['errors'].extend(load_errors)
    print(json.dumps(result, sort_keys=True, indent=2))
    if not result['complete']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
