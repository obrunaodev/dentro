"""Exercise real iaia PostgreSQL synchronization with rollback-only probes."""
import argparse
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path

import psycopg
from psycopg import sql

from rebuild.geography.normalize import normalize
from rebuild.geography.source import ROOT, decode
from rebuild.core.encoding import canonical
from rebuild.geography.sync import connect, load, synchronize
from rebuild.geography.test_geography import changed_capture, renamed


def database_snapshot(connection):
    """Capture every existing public row, including unrelated retained fixtures."""
    tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    return {name: sorted(repr(row) for row in connection.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier('public', name))).fetchall())
            for (name,) in tables}


def dated(capture, start):
    result = deepcopy(capture)
    for index, item in enumerate(result['documents']):
        item['retrieved_at'] = (start + timedelta(milliseconds=index)).isoformat()
    return result


def rename_and_classification(connection, capture, classification, start):
    before = database_snapshot(connection)
    with connection.transaction(force_rollback=True):
        changed = normalize(dated(renamed(capture, 5300108, 'C1 renamed statistical locality'), start), classification)
        result = synchronize(connection, changed)
        row = connection.execute("SELECT geography_id, name, kind, parent_id FROM public.dentro_iaia_geography WHERE ibge_code='5300108'").fetchone()
        assert row == ('ibge:locality:5300108', 'C1 renamed statistical locality', 'federal_district_locality', 'ibge:uf:53')
        assert result['inserted'] == 0 and result['changed'] == 1
    assert database_snapshot(connection) == before
    with connection.transaction(force_rollback=True):
        correction = decode(classification)
        correction['exceptions'][-1]['kind'] = 'federal_district_locality'
        changed = normalize(dated(capture, start), canonical(correction))
        assert synchronize(connection, changed)['changed'] == 1
        row = connection.execute("SELECT geography_id, kind FROM public.dentro_iaia_geography WHERE ibge_code='2605459'").fetchone()
        assert row == ('ibge:locality:2605459', 'federal_district_locality')
    assert database_snapshot(connection) == before
    print('PASS: real PostgreSQL rename and synthetic classification correction preserve IDs; both probes rolled back')


def semantic_replays(connection, capture, classification):
    before = database_snapshot(connection)
    nodes = before['dentro_iaia_geography']
    with connection.transaction(force_rollback=True):
        reordered = normalize(changed_capture(capture, lambda path, rows: rows.reverse()), classification)
        assert synchronize(connection, reordered)['changed'] == 0
        assert database_snapshot(connection)['dentro_iaia_geography'] == nodes
        correction = decode(classification)
        correction['rule'] += ' Verification metadata only.'
        changed = normalize(capture, canonical(correction))
        assert synchronize(connection, changed)['changed'] == 0
        assert database_snapshot(connection)['dentro_iaia_geography'] == nodes
    assert database_snapshot(connection) == before
    print('PASS: source ordering and classification metadata changes produce zero geography-row changes')


def stale_cohorts(connection, capture, classification, start):
    before = database_snapshot(connection)
    with connection.transaction(force_rollback=True):
        newer = normalize(dated(renamed(capture, 5300108, 'C1 newer locality name'), start), classification)
        synchronize(connection, newer)
        checkpoint = database_snapshot(connection)
        for candidate in (normalize(capture, classification),
                normalize(dated(renamed(capture, 5300108, 'C1 overlapping name'), start), classification)):
            try:
                synchronize(connection, candidate)
            except ValueError as error:
                assert 'Stale or overlapping' in str(error)
            else:
                raise AssertionError('Stale material change accepted')
            assert database_snapshot(connection) == checkpoint
        unchanged_old = normalize(renamed(capture, 5300108, 'C1 newer locality name'), classification)
        assert synchronize(connection, unchanged_old)['changed'] == 0
    assert database_snapshot(connection) == before
    print('PASS: older and overlapping material cohorts rejected atomically; unchanged old replay accepted')


def sql_failure(connection, capture, classification, start):
    before = database_snapshot(connection)
    with connection.transaction(force_rollback=True):
        connection.execute('''CREATE FUNCTION public.dentro_c11_verify_reject_name() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.name = 'C1 SQL failure probe' THEN RAISE EXCEPTION 'C1 injected SQL failure'; END IF; RETURN NEW; END $$''')
        connection.execute('''CREATE TRIGGER c11_test_failure BEFORE INSERT OR UPDATE ON public.dentro_iaia_geography
            FOR EACH ROW EXECUTE FUNCTION public.dentro_c11_verify_reject_name()''')
        first = decode(next(item['body'].encode() for item in capture['documents'] if item['url'].endswith('/municipios')))[0]['id']
        candidate = renamed(renamed(capture, first, 'C1 earlier successful write'), 5300108, 'C1 SQL failure probe')
        try:
            synchronize(connection, normalize(dated(candidate, start), classification))
        except psycopg.Error as error:
            assert 'C1 injected SQL failure' in str(error)
        else:
            raise AssertionError('Injected SQL failure did not execute')
        assert database_snapshot(connection) == before
    assert database_snapshot(connection) == before
    print('PASS: late SQL failure rolls back prior name writes, provenance insert and check receipt')


def malformed_and_omitted(connection, capture, classification):
    before = database_snapshot(connection)
    for candidate in (changed_capture(capture, lambda path, rows: rows.pop() if path == 'municipios' else None),
            changed_capture(capture, lambda path, rows: rows.append(deepcopy(rows[0])) if path == 'municipios' else None)):
        try:
            synchronize(connection, normalize(candidate, classification))
        except ValueError:
            pass
        else:
            raise AssertionError('Malformed source accepted')
        assert database_snapshot(connection) == before
    identity = next(node['ibge_code'] for node in normalize(capture, classification)['nodes']
                    if node['level'] == 'locality' and node['kind'] == 'municipality')
    omitted = changed_capture(capture, lambda path, rows: rows.__setitem__(slice(None),
        [row for row in rows if str(row.get('id') if path == 'municipios' else row.get('municipio-id')) != identity])
        if path == 'municipios' or 'view=nivelado' in path else None)
    try:
        synchronize(connection, normalize(omitted, classification))
    except ValueError as error:
        assert 'Existing territory omitted' in str(error)
    else:
        raise AssertionError('Existing territory implicitly retired')
    assert database_snapshot(connection) == before
    print('PASS: malformed/duplicate listings and consistently omitted existing territory preserve every table')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    capture = decode(args.snapshot.read_bytes())
    classification = (ROOT / 'classifications.json').read_bytes()
    validated = load(args.snapshot)
    with connect() as connection:
        before = database_snapshot(connection)
        counts = dict(connection.execute('SELECT level, count(*) FROM public.dentro_iaia_geography GROUP BY level').fetchall())
        assert counts == validated['counts']
        assert connection.execute("SELECT count(*) FROM public.dentro_iaia_geography WHERE kind='federal_district'").fetchone()[0] == 1
        boa = next(node for node in validated['nodes'] if node['ibge_code'] == '5101837')
        assert boa['parent_id'] == 'ibge:uf:51' and boa['kind'] == 'municipality'
        print('PASS: current official counts, distinct DF types and Boa Esperança null legacy hierarchy persisted')
        start = connection.execute('SELECT max(last_retrieved_at) FROM public.dentro_iaia_geography_check').fetchone()[0] + timedelta(seconds=10)
        rename_and_classification(connection, capture, classification, start)
        semantic_replays(connection, capture, classification)
        stale_cohorts(connection, capture, classification, start)
        sql_failure(connection, capture, classification, start)
        malformed_and_omitted(connection, capture, classification)
        assert database_snapshot(connection) == before
        retained = hashlib.sha256(repr(sorted(before.items())).encode()).hexdigest()
        print(f'PASS: all public tables and preexisting fixtures retained SHA-256 {retained}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
