"""Run explicitly synthetic PostgreSQL probes inside rollback-only transactions."""
import argparse
import base64
from copy import deepcopy
from datetime import timedelta
import hashlib
from pathlib import Path

import psycopg
from psycopg import sql

from rebuild.institutions.normalize import normalize
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect, load, synchronize
from rebuild.institutions.test_institutions import fixture


def database_snapshot(connection):
    """Capture every public table, including unrelated retained fixtures."""
    tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    return {name: sorted(repr(row) for row in connection.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier('public', name))).fetchall())
            for (name,) in tables}


def dated(capture, registry, start):
    result = deepcopy(capture)
    result['registry_sha256'] = digest(canonical(registry))
    for index, document in enumerate(result['documents']):
        document['retrieved_at'] = (start + timedelta(microseconds=index)).isoformat()
    return result


def changed_source(capture, source_key, old, new):
    result = deepcopy(capture)
    document = next(item for item in result['documents'] if item['source_key'] == source_key)
    raw = base64.b64decode(document['raw_base64'])
    assert old in raw, 'Synthetic change must address observed source bytes'
    raw = raw.replace(old, new)
    document['raw_base64'], document['sha256'] = base64.b64encode(raw).decode(), digest(raw)
    return result


def rename_and_stale(connection, capture, registry, start):
    before = database_snapshot(connection)
    changed = changed_source(capture, 'cmbh-institution',
        'alt="Câmara Municipal de Belo Horizonte"'.encode(), b'alt="C12 synthetic renamed legislative house"')
    identity = next(row['institution_id'] for row in normalize(capture, registry)['records'] if row['provider'] == 'cmbh')
    with connection.transaction(force_rollback=True):
        result = synchronize(connection, dated(changed, registry, start), registry)
        assert result['inserted'] == 0 and result['changed'] == 1
        assert connection.execute('SELECT name FROM public.dentro_iaia_institution WHERE institution_id=%s', (identity,)).fetchone()[0] == 'C12 synthetic renamed legislative house'
        checkpoint = database_snapshot(connection)
        for candidate in (capture, dated(capture, registry, start)):
            try:
                synchronize(connection, candidate, registry)
            except ValueError as error:
                assert 'Stale or overlapping' in str(error)
            else:
                raise AssertionError('Stale material change accepted')
            assert database_snapshot(connection) == checkpoint
        assert synchronize(connection, changed, registry)['changed'] == 0
    assert database_snapshot(connection) == before
    print('PASS: real PostgreSQL rename preserves provider identity; stale/overlapping rewinds rejected; old unchanged replay accepted; rolled back')


def synthetic_cohort(capture, registry, start):
    added_capture, added_registry = fixture()
    raw = base64.b64decode(added_capture['documents'][0]['raw_base64']).replace(b'</body>',
        b'<p>Synthetic municipal executive and legislative jurisdiction 3106200.</p></body>')
    added_capture['documents'][0]['raw_base64'] = base64.b64encode(raw).decode()
    added_capture['documents'][0]['sha256'] = digest(raw)
    for index, record in enumerate(added_registry['records']):
        record['attributes'].update(government_level='municipal', power='executive' if index == 0 else 'legislative',
                                    institution_type='prefeitura' if index == 0 else 'legislative_house')
        record['jurisdiction_id'], record['jurisdiction_basis'] = 'ibge:locality:3106200', 'institution_statement'
        record['classification_evidence'] = [{'source_key': 'synthetic',
            'exact_fragment': 'Synthetic municipal executive and legislative jurisdiction 3106200.',
            'fields': ['government_level', 'power', 'institution_type', 'jurisdiction_id']}]
    merged_registry, merged_capture = deepcopy(registry), deepcopy(capture)
    for key in ('sources', 'records', 'provider_authority'):
        merged_registry[key].extend(added_registry[key])
    merged_capture['documents'].extend(added_capture['documents'])
    return dated(merged_capture, merged_registry, start), merged_registry


def distinct_branches_and_geography(connection, capture, registry, start):
    before = database_snapshot(connection)
    candidate, expanded = synthetic_cohort(capture, registry, start)
    with connection.transaction(force_rollback=True):
        result = synchronize(connection, candidate, expanded)
        assert result['inserted'] == 2
        rows = connection.execute("SELECT institution_id,name,power,institution_type,jurisdiction_id FROM public.dentro_iaia_institution WHERE provider='synthetic-directory' ORDER BY power").fetchall()
        assert len(rows) == 2 and rows[0][0] != rows[1][0] and rows[0][1] == rows[1][1]
        assert {row[2] for row in rows} == {'executive', 'legislative'}
        assert {row[3] for row in rows} == {'prefeitura', 'legislative_house'}
        assert {row[4] for row in rows} == {'ibge:locality:3106200'}
        assert synchronize(connection, candidate, expanded)['changed'] == 0
    assert database_snapshot(connection) == before
    for geography in ('ibge:locality:3199999', 'ibge:uf:53', 'ibge:locality:5300108'):
        invalid = deepcopy(expanded)
        invalid['records'][-1]['jurisdiction_id'] = geography
        try:
            synchronize(connection, dated(candidate, invalid, start), invalid)
        except ValueError as error:
            assert 'geography' in str(error) or 'DF is not a municipality' in str(error)
        else:
            raise AssertionError('Invalid or nonmunicipal geography accepted as municipality')
        assert database_snapshot(connection) == before
    print('PASS: synthetic same-name/same-host Prefeitura and Câmara remain separate; duplicate replay stable; missing geography and both DF-as-municipality references rejected; rolled back')


def ownership_and_competence(connection, capture, registry, start):
    before = database_snapshot(connection)
    candidate, expanded = synthetic_cohort(capture, registry, start)
    statement = 'Synthetic state court with city competence; synthetic DF body with DF statistical-locality competence.'
    candidate = changed_source(candidate, 'synthetic', b'</body>', statement.encode() + b'</body>')
    court, district = expanded['records'][-2:]
    court['attributes'].update(government_level='state', power='judiciary', institution_type='court')
    district['attributes'].update(government_level='federal_district', power='executive', institution_type='unknown')
    district['jurisdiction_id'] = 'ibge:locality:5300108'
    for row in (court, district):
        row['classification_evidence'][0]['exact_fragment'] = statement
    with connection.transaction(force_rollback=True):
        result = synchronize(connection, dated(candidate, expanded, start), expanded)
        assert result['inserted'] == 2
        rows = connection.execute("SELECT government_level,power,jurisdiction_id FROM public.dentro_iaia_institution WHERE provider='synthetic-directory'").fetchall()
        assert ('state', 'judiciary', 'ibge:locality:3106200') in rows
        assert ('federal_district', 'executive', 'ibge:locality:5300108') in rows
    assert database_snapshot(connection) == before
    print('PASS: synthetic state-court city competence and DF-body statistical-locality competence retain independent ownership and jurisdiction axes; rolled back')


def failed_inputs(connection, capture, registry, start):
    before = database_snapshot(connection)
    omitted = deepcopy(registry)
    omitted['records'].pop()
    duplicate = deepcopy(registry)
    duplicate['records'].append(deepcopy(duplicate['records'][0]))
    malformed = deepcopy(capture)
    malformed['documents'][0]['sha256'] = '0' * 64
    missing_link = changed_source(capture, 'cnj-directory',
        b'href="https://www.cnj.jus.br/poder-judiciario/tribunais/tribunal-regional-federal-da-6a-regiao-trf6/"',
        b'href="https://example.org/withdrawn-record"')
    for candidate, rules in ((dated(capture, omitted, start), omitted), (dated(capture, duplicate, start), duplicate),
                             (malformed, registry), (missing_link, registry)):
        try:
            synchronize(connection, candidate, rules)
        except ValueError:
            pass
        else:
            raise AssertionError('Withdrawn, duplicate or corrupted evidence accepted')
        assert database_snapshot(connection) == before
    print('PASS: source withdrawal, duplicate native identity, raw-hash corruption and missing directory membership reject without deleting or changing rows/provenance/receipts')


def sql_failure(connection, capture, registry, start):
    before = database_snapshot(connection)
    candidate = changed_source(capture, 'tce-mg-institution',
        b'<title>Tribunal de Contas do Estado de Minas Gerais</title>', b'<title>C12 earlier successful write</title>')
    candidate = changed_source(candidate, 'cmbh-institution',
        'alt="Câmara Municipal de Belo Horizonte"'.encode(), b'alt="C12 SQL failure probe"')
    with connection.transaction(force_rollback=True):
        connection.execute('''CREATE FUNCTION public.dentro_c12_verify_reject_name() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.name='C12 SQL failure probe' THEN RAISE EXCEPTION 'C12 injected SQL failure'; END IF; RETURN NEW; END $$''')
        connection.execute('''CREATE TRIGGER c12_test_failure BEFORE INSERT OR UPDATE ON public.dentro_iaia_institution
            FOR EACH ROW EXECUTE FUNCTION public.dentro_c12_verify_reject_name()''')
        try:
            synchronize(connection, dated(candidate, registry, start), registry)
        except psycopg.Error as error:
            assert 'C12 injected SQL failure' in str(error)
        else:
            raise AssertionError('Late SQL failure did not execute')
        assert database_snapshot(connection) == before
    assert database_snapshot(connection) == before
    print('PASS: injected late SQL failure rolls back earlier row update, new raw documents, snapshot and success receipt')


def semantic_replay(connection, capture, registry):
    before = database_snapshot(connection)
    reordered = deepcopy(capture)
    reordered['documents'].reverse()
    with connection.transaction(force_rollback=True):
        assert synchronize(connection, reordered, registry)['changed'] == 0
        for document in normalize(capture, registry)['documents'].values():
            row = connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s',
                                     (document['metadata']['sha256'],)).fetchone()
            assert bytes(row[0]) == document['raw']
    assert database_snapshot(connection) == before
    print('PASS: semantic document-order replay changes zero institutions; exact raw bytes retained once per SHA-256; rolled back')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    capture, registry = load(args.snapshot)
    with connect() as connection:
        before = database_snapshot(connection)
        assert connection.execute('SELECT count(*) FROM public.dentro_iaia_institution').fetchone()[0] == 11
        assert connection.execute("SELECT count(*) FROM public.dentro_iaia_institution WHERE discovery_status='site_owner_candidate'").fetchone()[0] == 1
        start = connection.execute('SELECT max(last_retrieved_at) FROM public.dentro_iaia_institution_check').fetchone()[0] + timedelta(milliseconds=1)
        semantic_replay(connection, capture, registry)
        rename_and_stale(connection, capture, registry, start)
        distinct_branches_and_geography(connection, capture, registry, start)
        ownership_and_competence(connection, capture, registry, start)
        failed_inputs(connection, capture, registry, start)
        sql_failure(connection, capture, registry, start)
        assert database_snapshot(connection) == before
        retained = hashlib.sha256(repr(sorted(before.items())).encode()).hexdigest()
        print(f'PASS: every public table and preexisting fixture retained SHA-256 {retained}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
