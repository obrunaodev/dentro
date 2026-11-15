"""Qualify the retained observation prefix on an explicitly isolated PostgreSQL fixture."""
import hashlib
from datetime import date
from decimal import Decimal
import json
import os
import resource
import sys
import time
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from app.observation_content import storage_policy
from app.observation_storage import load_observation
from app.observation_storage_conversion import start_conversion, prepare_conversion
from app.observation_storage_migration import create_plan
from app.postgres import PostgresRepository

ROOT = Path('/work')
SAMPLE = Path('/sample/observations.copy')
DSN = os.environ['DENTRO_TEST_DATABASE_URL']
CANDIDATE = 'st15-real-sample'
SOURCE = 'p12-copy-sha256-834d2036513e1f539c75d7645e1af24bd2a5c94c13a1d50eaa70239b863a5f98'


def emit(stage, **data):
    print(json.dumps({'stage': stage, 'elapsed': time.monotonic() - START,
                      'peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, **data}, default=lambda value: int(value) if isinstance(value, Decimal) else str(value)), flush=True)


def copy_in(db, statement, path):
    with db.cursor().copy(statement) as copy, path.open('rb') as source:
        while chunk := source.read(1024 * 1024):
            copy.write(chunk)


def initialize():
    digest = hashlib.sha256()
    with SAMPLE.open('rb') as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    assert digest.hexdigest() == SOURCE.removeprefix('p12-copy-sha256-')
    repo = PostgresRepository(DSN)
    policy, descriptor = storage_policy()
    with psycopg.connect(DSN) as db:
        db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(%s,%s)',
                   (policy, json.dumps(descriptor, sort_keys=True, separators=(',', ':'))))
        db.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=%s", (policy,))
        copy_in(db, 'COPY source_runs(id,source_id,status,checked_at,result) FROM STDIN', ROOT / 'selected_runs.copy')
        db.execute('CREATE TABLE st15_original(id bigint PRIMARY KEY,run_id bigint NOT NULL,payload text NOT NULL)')
        copy_in(db, 'COPY st15_original(id,run_id,payload) FROM STDIN', SAMPLE)
        assert db.execute('SELECT count(*) FROM st15_original').fetchone()[0] == 8056
        assert db.execute('SELECT count(*) FROM st15_original o LEFT JOIN source_runs r ON r.id=o.run_id WHERE r.id IS NULL').fetchone()[0] == 0
        db.execute('INSERT INTO source_observations(id,run_id,payload) SELECT id,run_id,payload FROM st15_original')
        db.execute("SELECT setval(pg_get_serial_sequence('source_observations','id'), (SELECT max(id) FROM source_observations))")
        sizes = db.execute("SELECT sum(octet_length(payload)),pg_total_relation_size('source_observations'),pg_indexes_size('source_observations') FROM source_observations").fetchone()
    emit('initialized', sha256=digest.hexdigest(), rows=8056, baseline_logical=sizes[0], baseline_disk=sizes[1], baseline_index=sizes[2])
    plan = create_plan(repo, CANDIDATE, SOURCE)
    start_conversion(repo, plan['migration_id'], CANDIDATE, SOURCE, policy)
    (ROOT / 'plan.json').write_text(json.dumps(plan))
    emit('plan', **plan)


def verify_copy():
    records, pending = {}, b''
    with psycopg.connect(DSN) as db, db.cursor().copy('COPY (SELECT id,run_id,payload FROM st15_original ORDER BY id) TO STDOUT') as copy:
        for chunk in copy:
            pending += bytes(chunk)
            lines = pending.split(b'\n')
            pending = lines.pop()
            for line in lines:
                fields = line.split(b'\t', 2)
                assert len(fields) == 3
                identity = int(fields[0])
                assert identity not in records
                records[identity] = (int(fields[1]), hashlib.sha256(line + b'\n').hexdigest())
    assert not pending and len(records) == 8056
    digest = hashlib.sha256(json.dumps(sorted(records.items()), separators=(',', ':')).encode()).hexdigest()
    assert digest == '7dc75afcea0ef5b29a7d46972228188d48b1dbea47d51ca61837316703d6fdef'
    emit('copy_roundtrip', rows=len(records), canonical_sha256=digest)


def verify():
    from tools.normalize_observations import MigrationRepository
    repo = MigrationRepository(DSN)
    with repo.connection() as db:
        ids = [(r['id'], r['source_id']) for r in db.execute('SELECT o.id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id ORDER BY o.id')]
    for pass_name in ('first', 'repeat'):
        started = time.monotonic()
        with repo.connection() as db:
            for i, (identity, source) in enumerate(ids):
                loaded = load_observation(db, identity, source)
                original = db.execute('SELECT run_id,payload FROM st15_original WHERE id=?', (identity,)).fetchone()
                assert loaded.token.run_id == original['run_id'] and loaded.raw == original['payload'].encode()
                if (i + 1) % 1000 == 0:
                    emit('read_progress', pass_name=pass_name, rows=i + 1)
        emit('read', pass_name=pass_name, rows=len(ids), seconds=time.monotonic() - started)


def measure():
    with psycopg.connect(DSN) as db:
        components = db.execute('''SELECT
          (SELECT sum(octet_length(payload)) FROM source_observations),
          (SELECT coalesce(sum(octet_length(template)+octet_length(snapshot_id)+octet_length(policy_id)+
            octet_length(original_sha256)+octet_length(template_sha256)+4+4+4+4+8+8),0) FROM observation_snapshots),
          (SELECT coalesce(sum(octet_length(literal)+octet_length(blob_sha256)+octet_length(kind)+4+8),0) FROM observation_text_blobs),
          (SELECT coalesce(sum(octet_length(snapshot_id)+octet_length(blob_sha256)+octet_length(json_pointer)+4+4),0) FROM observation_snapshot_strings),
          (SELECT coalesce(sum(b.literal_bytes),0) FROM source_observations o JOIN observation_snapshot_strings s
            ON s.snapshot_id=o.payload_snapshot_id JOIN observation_text_blobs b USING(blob_sha256)),
          (SELECT coalesce(sum(literal_bytes),0) FROM observation_text_blobs),
          (SELECT count(*) FROM observation_text_blobs),
          (SELECT count(*) FROM observation_snapshot_strings),
          (SELECT coalesce(sum(4+8+coalesce(octet_length(payload_storage_policy_id),0)+
           coalesce(octet_length(original_payload_sha256),0)+coalesce(octet_length(payload_projection_sha256),0)+
           coalesce(octet_length(payload_snapshot_id),0)),0) FROM source_observations),
          (SELECT coalesce(sum(8+8+octet_length(canonical_policy)+octet_length(original_sha256)+8+
           octet_length(semantic_sha256)),0) FROM observation_listing_keys)''').fetchone()
        sizes = db.execute('''SELECT c.relname,pg_relation_size(c.oid),pg_total_relation_size(c.oid),pg_indexes_size(c.oid)
            FROM pg_class c WHERE c.relnamespace=current_schema()::regnamespace AND c.relkind IN ('r','p') AND c.relname IN
             ('source_observations','observation_snapshots','observation_snapshot_strings','observation_text_blobs',
              'observation_listing_keys','observation_storage_pins','observation_storage_policies',
              'observation_storage_migrations','observation_storage_conversions','observation_storage_conversion_items',
              'observation_storage_conversion_turns') ORDER BY c.relname''').fetchall()
        tuples = db.execute('''SELECT count(*) FROM st15_original a FULL JOIN source_observations b USING(id)
            WHERE a.id IS NULL OR b.id IS NULL OR a.run_id IS DISTINCT FROM b.run_id''').fetchone()[0]
        refs = db.execute('''WITH expected AS (
             SELECT DISTINCT d->>'sha256' AS digest,o.id AS observation_id,r.source_id,d->>'url' AS document_url
             FROM st15_original o JOIN source_runs r ON r.id=o.run_id,
             jsonb_array_elements(CASE WHEN jsonb_typeof(o.payload::jsonb->'documents')='array'
                THEN o.payload::jsonb->'documents' ELSE '[]'::jsonb END) d
             WHERE jsonb_typeof(d->'sha256')='string' AND jsonb_typeof(d->'url')='string'
                AND length(d->>'sha256')=64 AND ltrim(d->>'sha256','0123456789abcdef')=''
                AND length(d->>'url')>0),
             difference AS ((SELECT * FROM expected EXCEPT SELECT digest,observation_id,source_id,document_url FROM source_document_references)
                UNION ALL (SELECT digest,observation_id,source_id,document_url FROM source_document_references EXCEPT SELECT * FROM expected))
             SELECT (SELECT count(*) FROM expected),(SELECT count(*) FROM difference)''').fetchone()
        assert tuples == 0 and refs[1] == 0
    emit('measurement', projection=components[0], snapshots=components[1], blobs=components[2], slots=components[3],
         eligible_occurrences=components[4], unique_literals=components[5], unique_blobs=components[6],
         slot_rows=components[7], bindings=components[8], listing_keys=components[9], pg_relations=sizes, tuple_mismatches=tuples, expected_document_references=refs[0], document_reference_differences=refs[1])


def physical():
    with psycopg.connect(DSN) as db:
        rows = db.execute("""SELECT c.relname,pg_relation_size(c.oid),pg_total_relation_size(c.oid),pg_indexes_size(c.oid)
            FROM pg_class c WHERE c.relnamespace=current_schema()::regnamespace AND c.relkind='r'
            AND (c.relname='source_observations' OR c.relname LIKE 'observation_%') ORDER BY c.relname""").fetchall()
    emit('physical', relations=rows, total_bytes=sum(row[2] for row in rows), index_bytes=sum(row[3] for row in rows))


def auxiliary():
    tables = ('observation_storage_pins','observation_storage_policies', 'observation_storage_control',
        'observation_storage_migrations','observation_storage_migration_items', 'observation_storage_conversions',
        'observation_storage_conversion_items','observation_storage_conversion_turns')
    from psycopg import sql
    values = {}
    with psycopg.connect(DSN) as db:
        for table in tables:
            values[table] = db.execute(sql.SQL('SELECT count(*),coalesce(sum(octet_length(row_to_json(t)::text)),0) FROM {} t').format(sql.Identifier(table))).fetchone()
    emit('auxiliary_json_upper_bound', tables=values)


def classify():
    from app.assessment import assess_observation
    from tools.normalize_observations import MigrationRepository
    repo = MigrationRepository(DSN)
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    stop = int(sys.argv[3]) if len(sys.argv) > 3 else 8056
    assert 0 <= start < stop <= 8056
    hashes = [hashlib.sha256(), hashlib.sha256()]
    caches = [{}, {}]
    errors = []
    with repo.connection() as db:
        ids = [(r['id'], r['source_id']) for r in db.execute('SELECT o.id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id ORDER BY o.id LIMIT ? OFFSET ?', (stop-start, start))]
        assert len(ids) == stop-start
        emit('classification_scope', start=start, stop=stop, first_id=ids[0][0], last_id=ids[-1][0], ids_sha256=hashlib.sha256(','.join(str(row[0]) for row in ids).encode()).hexdigest())
        for index, (identity, source) in enumerate(ids):
            original = db.execute('SELECT payload FROM st15_original WHERE id=?', (identity,)).fetchone()['payload'].encode()
            restored = load_observation(db, identity, source).raw
            results = []
            for side, raw in enumerate((original, restored)):
                key = (source, hashlib.sha256(raw).hexdigest())
                if key not in caches[side]:
                    try:
                        result = assess_observation(source, json.loads(raw), date(2026, 11, 15))
                        caches[side][key] = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
                    except (ValueError, TypeError, KeyError, AttributeError) as exc:
                        errors.append({'id': identity, 'side': side, 'exception': type(exc).__name__})
                        caches[side][key] = 'ERROR:' + type(exc).__name__
                results.append(caches[side][key])
                hashes[side].update(f'{identity}:{results[-1]}\n'.encode())
            assert results[0] == results[1]
            if (index + 1) % 50 == 0:
                emit('classification_progress', rows=start + index + 1, errors=len(errors))
        emit('classification', start=start, stop=stop, rows=len(ids), original_hash=hashes[0].hexdigest(), restored_hash=hashes[1].hexdigest(),
             unique_original=len(caches[0]), unique_restored=len(caches[1]), errors=errors)
        assert hashes[0].digest() == hashes[1].digest() and not errors


def classification_coverage():
    with psycopg.connect(DSN) as db:
        original = [row[0] for row in db.execute('SELECT id FROM st15_original ORDER BY id')]
        candidate = [row[0] for row in db.execute('SELECT id FROM source_observations ORDER BY id')]
    assert original == candidate and len(original) == 8056 and len(set(original)) == 8056
    ranges = []
    for start, stop in ((0, 6500), (6500, 6700), (6700, 6850), (6850, 7300), (7300, 8056)):
        ids = original[start:stop]
        ranges.append({'start':start, 'stop':stop, 'count':len(ids), 'first_id':ids[0], 'last_id':ids[-1],
            'ids_sha256':hashlib.sha256(','.join(map(str, ids)).encode()).hexdigest()})
    assert sum(row['count'] for row in ranges) == len(original)
    emit('classification_coverage', count=len(original), missing=0, extra=0, overlap=0, ranges=ranges)


def temperature_setup():
    with psycopg.connect(DSN) as db:
        db.execute('CREATE SCHEMA st15_temperature')
    target = psycopg.conninfo.make_conninfo(DSN, options='-csearch_path=st15_temperature')
    repo = PostgresRepository(target)
    policy, descriptor = storage_policy()
    with repo.connection() as db:
        db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(?,?)',
                   (policy, json.dumps(descriptor, sort_keys=True, separators=(',', ':'))))
        db.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=?", (policy,))
        db.execute('CREATE TABLE chosen_ids AS SELECT id,run_id FROM public.st15_original ORDER BY octet_length(payload) DESC,id LIMIT 20')
        db.execute('INSERT INTO source_runs SELECT r.* FROM public.source_runs r WHERE r.id IN (SELECT run_id FROM chosen_ids)')
        db.execute('INSERT INTO source_observations(id,run_id,payload) SELECT o.id,o.run_id,o.payload FROM public.st15_original o JOIN chosen_ids c ON c.id=o.id')
        db.raw.execute(Path('/proof/deploy/sql/page-validation-roles.sql').read_text())
        db.raw.execute(Path('/proof/deploy/sql/storage-write-roles.sql').read_text())
        count = db.execute('SELECT count(*) AS rows,sum(octet_length(payload)) AS bytes FROM source_observations').fetchone()
    emit('temperature_setup', rows=count['rows'], bytes=count['bytes'], schema='st15_temperature')


def largest_setup():
    with psycopg.connect(DSN) as db:
        db.execute('CREATE SCHEMA st15_largest')
    target = psycopg.conninfo.make_conninfo(DSN, options='-csearch_path=st15_largest')
    repo = PostgresRepository(target)
    policy, descriptor = storage_policy()
    with repo.connection() as db:
        db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(?,?)',
            (policy, json.dumps(descriptor, sort_keys=True, separators=(',', ':'))))
        db.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=?", (policy,))
        db.execute('INSERT INTO source_runs SELECT r.* FROM st15_temperature.source_runs r JOIN st15_temperature.source_observations o ON o.run_id=r.id WHERE o.id=16311')
        db.execute('INSERT INTO source_observations(id,run_id,payload) SELECT id,run_id,payload FROM st15_temperature.source_observations WHERE id=16311 AND payload_storage_version=1')
        db.raw.execute(Path('/proof/deploy/sql/page-validation-roles.sql').read_text())
        db.raw.execute(Path('/proof/deploy/sql/storage-write-roles.sql').read_text())
        row = db.execute('SELECT id,octet_length(payload) AS bytes FROM source_observations').fetchone()
    assert row['id'] == 16311 and row['bytes'] == 8283316
    emit('largest_setup', identity=row['id'], bytes=row['bytes'])


def temperature_start():
    from tools.normalize_observations import MigrationRepository
    repo = MigrationRepository(DSN)
    plan = create_plan(repo, 'st15-temperature', SOURCE)
    start_conversion(repo, plan['migration_id'], 'st15-temperature', SOURCE, plan['policy_id'])
    (ROOT / 'temperature-plan.json').write_text(json.dumps(plan))
    emit('temperature_plan', **plan)


def temperature_read():
    from tools.normalize_observations import MigrationRepository
    repo = MigrationRepository(DSN)
    with repo.connection() as db:
        ids = [(r['id'], r['source_id']) for r in db.execute('SELECT o.id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id ORDER BY o.id LIMIT 100')]
    for label in ('first_after_server_restart', 'repeat'):
        started = time.monotonic()
        with repo.connection() as db:
            for identity, source in ids:
                load_observation(db, identity, source)
        emit('temperature_read', label=label, rows=len(ids), seconds=time.monotonic()-started)


def temperature_prepare():
    from tools.normalize_observations import MigrationRepository
    repo = MigrationRepository(DSN)
    plan = json.loads((ROOT / 'temperature-plan.json').read_text())
    for label in ('first_after_server_restart', 'repeat'):
        started = time.monotonic()
        turn = prepare_conversion(repo, plan['migration_id'], 'st15-temperature', SOURCE, plan['policy_id'], 0)
        emit('temperature_prepare', label=label, rows=len(turn.items), bytes=turn.input_bytes,
             cursor=turn.cursor, seconds=time.monotonic()-started)


def verify_temperature():
    from tools.normalize_observations import MigrationRepository
    reference = os.environ['ST15_REFERENCE_DSN']
    params = psycopg.conninfo.conninfo_to_dict(reference)
    if params.get('host') != '/reference_socket' or params.get('dbname') != 'fixture':
        raise ValueError('ST15 temperature reference must use the original fixture socket')
    repo = MigrationRepository(DSN)
    with psycopg.connect(reference) as original, repo.connection() as db:
        assert original.execute('SELECT system_identifier::text FROM pg_control_system()').fetchone()[0] == os.environ['ST15_REFERENCE_IDENTIFIER']
        rows = list(db.execute('SELECT o.id,o.run_id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id ORDER BY o.id'))
        assert len(rows) == 20
        for row in rows:
            actual = load_observation(db, row['id'], row['source_id'])
            before = original.execute('SELECT o.run_id,r.source_id,o.payload FROM public.st15_original o JOIN public.source_runs r ON r.id=o.run_id WHERE o.id=%s', (row['id'],)).fetchone()
            assert before[0] == row['run_id'] and before[1] == row['source_id'] and actual.raw == before[2].encode()
            original_refs = set(original.execute('SELECT digest,observation_id,source_id,document_url FROM public.source_document_references WHERE observation_id=%s', (row['id'],)).fetchall())
            restored_refs = {tuple(ref.values()) for ref in db.execute('SELECT digest,observation_id,source_id,document_url FROM source_document_references WHERE observation_id=?', (row['id'],))}
            assert original_refs == restored_refs
    emit('temperature_exact', rows=len(rows), differences=0, reference_differences=0)


def verify_largest():
    from tools.normalize_observations import MigrationRepository
    reference = os.environ['ST15_REFERENCE_DSN']
    params = psycopg.conninfo.conninfo_to_dict(reference)
    if params.get('host') != '/reference_socket' or params.get('dbname') != 'fixture':
        raise ValueError('ST15 largest reference must use the original fixture socket')
    with psycopg.connect(reference) as original, MigrationRepository(DSN).connection() as db:
        assert original.execute('SELECT system_identifier::text FROM pg_control_system()').fetchone()[0] == os.environ['ST15_REFERENCE_IDENTIFIER']
        row = db.execute('SELECT o.id,o.run_id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE o.id=16311').fetchone()
        actual = load_observation(db, row['id'], row['source_id'])
        before = original.execute('SELECT o.run_id,r.source_id,o.payload FROM public.st15_original o JOIN public.source_runs r ON r.id=o.run_id WHERE o.id=%s', (row['id'],)).fetchone()
        assert before[0] == row['run_id'] and before[1] == row['source_id'] and actual.raw == before[2].encode()
    emit('largest_exact', identity=row['id'], bytes=len(actual.raw), sha256=hashlib.sha256(actual.raw).hexdigest())


def guard_fixture():
    expected = os.environ['ST15_SYSTEM_IDENTIFIER']
    params = psycopg.conninfo.conninfo_to_dict(DSN)
    if params.get('host') != '/socket' or params.get('dbname') != 'fixture':
        raise ValueError('ST15 requires its isolated fixture socket and database')
    with psycopg.connect(DSN, autocommit=True) as db:
        identity = db.execute('SELECT system_identifier::text,current_database(),inet_server_addr() FROM pg_control_system()').fetchone()
    if identity != (expected, 'fixture', None):
        raise ValueError('ST15 fixture identity does not match')


START = time.monotonic()
if __name__ == '__main__':
    guard_fixture()
    {'initialize': initialize, 'verify': verify, 'classify': classify, 'verify-copy': verify_copy, 'measure': measure, 'auxiliary': auxiliary, 'physical': physical, 'classification-coverage': classification_coverage, 'largest-setup': largest_setup, 'temperature-setup': temperature_setup, 'temperature-start': temperature_start, 'temperature-read': temperature_read, 'temperature-prepare': temperature_prepare, 'verify-temperature': verify_temperature, 'verify-largest': verify_largest}[sys.argv[1]]()
