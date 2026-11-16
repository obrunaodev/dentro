"""Independently validate ST16 catalog preservation and the bounded additive delta."""
import argparse
import json
from pathlib import Path
import re

FINGERPRINT = 'c37cc9aca58ef311940a87dd61dacb53a11df789b6d4c03d4d1f2e9092e9aac5'
NEW_TABLES = set('''source_document_references ingestion_registered_manifests
ingestion_retirement_selections ingestion_destination_continuity ingestion_retirement_bindings
ingestion_retirement_members observation_storage_policies observation_text_blobs observation_snapshots
observation_snapshot_strings observation_storage_pins observation_storage_control observation_listing_keys
observation_write_receipts observation_storage_migrations observation_storage_migration_items
observation_storage_conversions observation_storage_conversion_turns observation_storage_conversion_items
observation_storage_reversals observation_storage_reverse_turns observation_storage_reverse_items'''.split())
NEW_COLUMNS = {
    ('source_observations', 'payload_storage_version'): ['integer', True, '1'],
    ('source_observations', 'payload_storage_policy_id'): ['text', False, None],
    ('source_observations', 'payload_storage_generation'): ['bigint', True, '0'],
    ('source_observations', 'original_payload_sha256'): ['text', False, None],
    ('source_observations', 'payload_projection_sha256'): ['text', False, None],
    ('source_observations', 'payload_snapshot_id'): ['text', False, None],
    ('worker_jobs', 'observation_operation_epoch'): ['text', False, None],
}
NEW_FUNCTIONS = set('''document_reference_guard() document_reference_observation_guard()
document_reference_run_guard() document_reference_populate() observation_storage_immutable()
observation_storage_slot_insert() observation_storage_complete() observation_storage_binding()
observation_receipt_guard() observation_receipt_parent_guard() observation_writer_commit_guard()
observation_migration_identity_guard() observation_conversion_checkpoint_guard()
observation_reverse_checkpoint_guard() observation_rollback_mode_guard()
observation_packet_verify(jsonb) observation_packet_intern(jsonb)
observation_storage_write(bigint,jsonb,jsonb,text) observation_storage_fence(jsonb)'''.split())
NEW_TRIGGERS = {
    ('source_document_references', 'document_reference_insert_guard'),
    ('source_observations', 'document_reference_observation_guard'),
    ('source_observations', 'document_reference_populate'),
    ('source_runs', 'document_reference_run_guard'),
    *((table, 'observation_content_immutable') for table in (
        'observation_storage_policies', 'observation_text_blobs',
        'observation_snapshots', 'observation_snapshot_strings')),
    ('observation_snapshot_strings', 'observation_storage_slot_insert'),
    ('observation_snapshots', 'observation_storage_complete'),
    ('source_observations', 'observation_storage_binding'),
    ('observation_listing_keys', 'observation_listing_key_immutable'),
    ('observation_write_receipts', 'observation_receipt_guard'),
    ('source_runs', 'observation_receipt_parent_guard'),
    ('source_observations', 'observation_writer_commit_guard'),
    ('observation_storage_migrations', 'observation_migration_identity_guard'),
    ('observation_storage_migration_items', 'observation_migration_item_immutable'),
    ('observation_storage_conversions', 'observation_conversion_checkpoint_guard'),
    ('observation_storage_conversion_turns', 'observation_conversion_turn_immutable'),
    ('observation_storage_conversion_items', 'observation_conversion_item_immutable'),
    ('observation_storage_reversals', 'observation_reverse_checkpoint_guard'),
    ('observation_storage_reverse_turns', 'observation_reverse_turn_immutable'),
    ('observation_storage_reverse_items', 'observation_reverse_item_immutable'),
    ('observation_storage_control', 'observation_rollback_mode_guard'),
}
NEW_OLD_TABLE_CONSTRAINTS = {
    ('source_observations', name) for name in ('observation_storage_binding_shape',
        'observation_storage_snapshot_fk', 'observation_storage_policy_fk',
        'observation_writer_commit_guard')}
ACL_TABLES = {'ingestion_retired_jobs', 'ingestion_retirement_plans'}
APP_ROLES = {'dentro_application', 'dentro_page_validator'}


def keyed(rows, positions):
    """Reject duplicate or malformed external catalog rows."""
    if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
        raise ValueError('Catalog collection must be a list of row lists')
    result = {}
    for row in rows:
        if len(row) <= max(positions):
            raise ValueError('Truncated catalog row')
        key = tuple(row[index] for index in positions)
        if key in result:
            raise ValueError('Duplicate catalog identity: ' + repr(key))
        result[key] = row
    return result


def preserved(before, after, label, positions, errors):
    old, new = keyed(before, positions), keyed(after, positions)
    for key, value in old.items():
        if new.get(key) != value:
            errors.append(label + ' changed or removed: ' + repr(key))
    return old, new


def release_functions():
    """Extract expected function bodies from the exact qualified repository release."""
    from app import postgres
    contract = postgres.schema_contract()
    if contract['fingerprint'] != FINGERPRINT or max(contract['versions']) != 67:
        raise ValueError('Unqualified repository schema contract')
    fields = ('SCHEMA', 'PLATFORM_SCHEMA', 'POSTGRES_ENROLLMENT_SCHEMA',
        'DOCUMENT_REFERENCE_SCHEMA', 'POSTGRES_DOCUMENT_REFERENCES', 'SELECTION_SCHEMA',
        'SELECTION_SECURITY', 'CONTINUITY_SCHEMA', 'CONTINUITY_SECURITY', 'RETIREMENT_SCHEMA',
        'RETIREMENT_SECURITY', 'OBSERVATION_STORAGE_SCHEMA', 'OBSERVATION_STORAGE_SECURITY',
        'OBSERVATION_LISTING_SCHEMA', 'OBSERVATION_COMMIT_SCHEMA', 'OBSERVATION_MIGRATION_SCHEMA',
        'OBSERVATION_CONVERSION_SCHEMA', 'OBSERVATION_REVERSE_SCHEMA', 'OBSERVATION_WRITE_SCHEMA')
    scripts = ''.join(getattr(postgres, field) for field in fields)
    pattern = r'CREATE OR REPLACE FUNCTION\s+(\w+)\s*(\(.*?\bAS\s+)(\$\w*\$)(.*?)\3'
    definitions = {match[0]: (match[1], match[3])
        for match in re.findall(pattern, scripts, re.I | re.S)}
    bodies, headers = {}, {}
    for signature in NEW_FUNCTIONS:
        header, bodies[signature] = definitions[signature.split('(')[0]]
        returns = re.search(r'\bRETURNS\s+(.*?)\bLANGUAGE\b', header, re.I | re.S)
        headers[signature] = {'returns': re.sub(r'\s+', '', returns[1]).lower(),
            'security_definer': bool(re.search(r'\bSECURITY DEFINER\b', header, re.I)),
            'search_path': bool(re.search(r'SET search_path FROM CURRENT', header, re.I))}
    return {'schema_fingerprint': FINGERPRINT, 'bodies': bodies, 'headers': headers}


def validate_function_header(signature, definition, expected, errors):
    returns = re.search(r'\bRETURNS\s+(.*?)\bLANGUAGE\b', definition, re.I | re.S)
    actual_returns = re.sub(r'\s+', '', returns[1]).lower() if returns else None
    security = bool(re.search(r'\bSECURITY DEFINER\b', definition, re.I))
    configs = dict(re.findall(r'^\s*SET (\w+) TO ([^\n]+)$', definition, re.M))
    wanted = {'search_path': "'public', 'pg_catalog', 'pg_temp'"} if expected['search_path'] else {}
    normalized = {key: re.sub(r"[\s']", '', value) for key, value in configs.items()}
    wanted = {key: re.sub(r"[\s']", '', value) for key, value in wanted.items()}
    if (actual_returns != expected['returns'] or security != expected['security_definer']
            or normalized != wanted or not re.search(r'LANGUAGE plpgsql\b', definition, re.I)):
        errors.append('New function header differs from qualified source: ' + signature)


def validate_structure(before, after, expected, errors):
    old, new = preserved(before['columns'], after['columns'], 'column', (0, 1), errors)
    old_tables = {row[0] for row in before['table_acl']}
    new_tables = {row[0] for row in after['table_acl']}
    if new_tables - old_tables != NEW_TABLES or old_tables - new_tables:
        errors.append('Unexpected added or removed tables')
    added = {key: row[2:] for key, row in new.items() if key not in old and key[0] in old_tables}
    if added != NEW_COLUMNS:
        errors.append('Unexpected old-table column additions/defaults')
    old, new = preserved(before['functions'], after['functions'], 'function', (0,), errors)
    added_functions = set(new) - set(old)
    if added_functions != {(name,) for name in NEW_FUNCTIONS}:
        errors.append('Unexpected function additions')
    if (expected.get('schema_fingerprint') != FINGERPRINT
            or set(expected.get('bodies', {})) != NEW_FUNCTIONS
            or set(expected.get('headers', {})) != NEW_FUNCTIONS):
        errors.append('Expected function release proof does not match qualified schema')
        return
    for key in added_functions:
        definition = new[key][2]
        body = re.search(r'\bAS\s+(\$\w*\$)(.*?)\1', definition, re.I | re.S)
        if new[key][1] != 'f' or not body or body[2] != expected['bodies'][key[0]]:
            errors.append('New function body differs from qualified source: ' + key[0])
        validate_function_header(key[0], definition, expected['headers'][key[0]], errors)


def validate_triggers(before, after, errors):
    old, new = preserved(before, after, 'trigger', (0, 1), errors)
    added = set(new) - set(old)
    if added != NEW_TRIGGERS:
        errors.append('Unexpected trigger additions')
    deferred = {'observation_storage_complete', 'observation_writer_commit_guard'}
    for key in added:
        row = new[key]
        if row[2] != 'O':
            errors.append('New trigger is not enabled: ' + repr(key))
        is_deferred = 'DEFERRABLE INITIALLY DEFERRED' in row[3]
        if is_deferred != (key[1] in deferred):
            errors.append('Unexpected new trigger deferral: ' + repr(key))


def validate_constraints(before, after, old_tables, errors):
    old, new = preserved(before['constraints'], after['constraints'], 'constraint', (0, 1), errors)
    added_on_old = {key for key in new if key not in old and key[0] in old_tables}
    if added_on_old != NEW_OLD_TABLE_CONSTRAINTS:
        errors.append('Unexpected constraints on original tables')
    for key in added_on_old:
        if key[1] == 'observation_writer_commit_guard':
            if new[key][2:] != ['TRIGGER DEFERRABLE INITIALLY DEFERRED', True, True, True]:
                errors.append('Writer constraint trigger definition differs')
        elif new[key][3:] != [False, False, False]:
            errors.append('Storage constraint must remain NOT VALID/nondeferrable: ' + repr(key))
    old, new = preserved(before['indexes'], after['indexes'], 'index', (0,), errors)
    for key in set(new) - set(old):
        if new[key][2:] != [True, True, True]:
            errors.append('New index is not valid/ready/live: ' + repr(key))
        relation = re.search(r'\bON public\.(\w+) USING btree\b', new[key][1])
        if not relation or relation[1] not in NEW_TABLES | {'source_observations'}:
            errors.append('Unexpected added index relation or method: ' + repr(key))
        if relation and relation[1] == 'source_observations':
            definition = ('CREATE INDEX observation_snapshot_binding ON public.source_observations '
                'USING btree (payload_snapshot_id) WHERE (payload_snapshot_id IS NOT NULL)')
            if new[key][1] != definition:
                errors.append('Unexpected new observation index definition')


def validate_acls(before, after, old_acl, new_acl, errors):
    old = keyed(before['table_acl'], (0,))
    new = keyed(after['table_acl'], (0,))
    for key, row in old.items():
        if key not in new or new[key][2] != row[2]:
            errors.append('Original table owner changed: ' + repr(key))
        if key[0] not in ACL_TABLES and new.get(key) != row:
            errors.append('Original table ACL changed: ' + repr(key))
    owner = old[('source_observations',)][2]
    if any(row[2] != owner for key, row in new.items() if key not in old):
        errors.append('New table owner differs from qualified schema operator')
    if set(old_acl['roles']) != set(new_acl['roles']):
        errors.append('Application role presence changed')
    old_rows = {tuple(row) for row in old_acl['table_privileges']}
    new_rows = {tuple(row) for row in new_acl['table_privileges']}
    for name in ACL_TABLES:
        owner = old[(name,)][2]
        retained = {row for row in old_rows if row[0] == name and row[1] not in APP_ROLES | {'PUBLIC'}}
        desired = retained | {(name, role, owner, 'SELECT', False)
            for role in set(old_acl['roles']) & APP_ROLES}
        if {row for row in new_rows if row[0] == name} != desired:
            errors.append('Retirement ACL does not match exact exception: ' + name)


def validate(before, after, expected):
    """Return findings without reading a database or modifying input artifacts."""
    errors = []
    for value in (before, after):
        if set(value) != {'basic', 'extra', 'acl'}:
            raise ValueError('Expected basic, extra and acl snapshot groups')
    validate_structure(before['basic'], after['basic'], expected, errors)
    validate_triggers(before['basic']['triggers'], after['basic']['triggers'], errors)
    old_tables = {row[0] for row in before['basic']['table_acl']}
    validate_constraints(before['extra'], after['extra'], old_tables, errors)
    for group, positions in (('function_acls', (0,)), ('column_acls', (0, 1))):
        old, new = preserved(before['extra'][group], after['extra'][group], group, positions, errors)
        if group == 'function_acls':
            expected_new = {(name,) for name in NEW_FUNCTIONS}
            if set(new) - set(old) != expected_new:
                errors.append('Unexpected function ACL identities')
            owner = keyed(before['basic']['table_acl'], (0,))[('source_observations',)][2]
            if any(row[2] != owner for key, row in new.items() if key not in old):
                errors.append('New function owner differs from qualified schema operator')
    validate_acls(before['basic'], after['basic'], before['acl'], after['acl'], errors)
    return {'matched': not errors, 'errors': errors,
        'scope': 'catalog preservation and bounded additive delta; data preservation is separate'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--emit-release-functions', action='store_true')
    parser.add_argument('paths', nargs='*')
    args = parser.parse_args()
    if args.emit_release_functions:
        print(json.dumps(release_functions(), sort_keys=True, indent=2))
        return
    if len(args.paths) != 7:
        parser.error('Expected before basic/extra/acl, after basic/extra/acl, release-functions JSON')
    values = [json.loads(Path(path).read_text()) for path in args.paths]
    before = dict(zip(('basic', 'extra', 'acl'), values[:3]))
    after = dict(zip(('basic', 'extra', 'acl'), values[3:6]))
    result = validate(before, after, values[6])
    print(json.dumps(result, sort_keys=True, indent=2))
    if not result['matched']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
