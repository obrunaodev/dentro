"""Run rollback-only C2.1 PostgreSQL integration probes."""
import copy
from datetime import timedelta
import hashlib
from pathlib import Path
import sys
import argparse

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace'
sys.path.insert(0, str(ROOT / 'rebuild/institutions'))
from publisher import load_artifacts, qualify, qualification_report
from publisher import load_municipal_artifacts, qualify_municipal_records, municipal_record_report
from sync import connect


def snapshot(connection):
    names = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    return {name: sorted(repr(row) for row in connection.execute(
        sql.SQL('SELECT * FROM {}').format(sql.Identifier('public', name))).fetchall()) for (name,) in names}


def rejected(policy, raw, text, mutate, reason):
    changed = copy.deepcopy(policy)
    mutate(changed)
    try:
        with connect() as connection:
            qualify(connection, changed, raw, text)
    except ValueError:
        print('PASS: rejected ' + reason)
    else:
        raise AssertionError('Accepted ' + reason)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--municipal-records', action='store_true')
    args = parser.parse_args()
    if args.municipal_records:
        policy, records = load_municipal_artifacts(ROOT / 'rebuild/publishers/municipal_policy.json')
        with connect() as connection:
            before = snapshot(connection)
            with connection.transaction(force_rollback=True):
                first = qualify_municipal_records(connection, policy, records)
                second = qualify_municipal_records(connection, policy, records)
                assert first == second and len(first['observations']) == 2
                report = municipal_record_report(connection, policy)
                assert report['state'] == 'qualified' and report['page_reader_qualified'] is False
                assert len(report['observations']) >= 4
                assert {row['policy_state'] for row in report['observations']} == {'current', 'historical_policy'}
                assert {row['reader_medium'] for row in report['observations']} == {'official_act_record'}
            assert snapshot(connection) == before
            print('PASS: two DOM issuer records replay idempotently; report limits reader to official act records; transaction rolled back')
            receipt = hashlib.sha256(repr(sorted(before.items())).encode()).hexdigest()
            print(f'PASS: every iaia public table retained row snapshot SHA-256 {receipt}')
        return 0
    policy, raw, text = load_artifacts(ROOT / 'rebuild/publishers/tribunal_policy.json',
        EVIDENCE / 'dou-2025-07-31-section-3-page-212.pdf')
    with connect() as connection:
        before = snapshot(connection)
        with connection.transaction(force_rollback=True):
            first = qualify(connection, policy, raw, text)
            second = qualify(connection, policy, raw, text)
            assert first == second and first['qualification_kind'] == 'exact_issue'
            assert connection.execute('SELECT count(*) FROM public.dentro_iaia_publisher_relationship').fetchone()[0] >= 1
            assert connection.execute('SELECT count(*) FROM public.dentro_iaia_reader_qualification').fetchone()[0] >= 1
            report = qualification_report(connection,policy)
            assert report['state'] == 'qualified'
            assert report['anchor_revalidated'] is True
            assert any(row['qualification_state']=='current_exact_issue' for row in report['qualifications'])
            changed_policy = copy.deepcopy(policy)
            changed_policy['relationship']['act_scope'] += '; changed review'
            changed_report = qualification_report(connection,changed_policy)
            assert changed_report['state'] == 'pending_recheck'
            assert changed_report['qualifications'][0]['qualification_state'] == 'historical_policy'
        assert snapshot(connection) == before
        print('PASS: same source page repeated in one transaction is idempotent; exact issue only; rolled back')
        print('PASS: report revalidates current C1 anchor; changed publisher policy leaves old row historical pending recheck')

        def trigger_failure():
            with connection.transaction(force_rollback=True):
                connection.execute('''CREATE FUNCTION public.c21_injected_reader_failure() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'C2.1 injected qualification failure'; END $$''')
                connection.execute('''CREATE TRIGGER c21_reader_failure BEFORE INSERT ON public.dentro_iaia_reader_qualification
                    FOR EACH ROW EXECUTE FUNCTION public.c21_injected_reader_failure()''')
                try:
                    qualify(connection, policy, raw, text)
                except psycopg.Error as error:
                    assert 'C2.1 injected qualification failure' in str(error)
                else:
                    raise AssertionError('Injected SQL failure did not run')
        trigger_failure()
        assert snapshot(connection) == before
        print('PASS: late SQL failure rolls back content bytes and authority relationship atomically')

        latest = connection.execute('''SELECT started_at,retrieved_at FROM public.dentro_iaia_directory_check
            WHERE scope_key=%s ORDER BY retrieved_at DESC,(outcome='unresolved') DESC,check_id DESC LIMIT 1''',
            (policy['institution']['directory_scope_key'],)).fetchone()
        instant = latest[1] + timedelta(seconds=2)
        with connection.transaction(force_rollback=True):
            qualify(connection,policy,raw,text)
            connection.execute('''INSERT INTO public.dentro_iaia_directory_check
                (scope_key,revision,document_digest,policy_digest,metadata,started_at,retrieved_at,outcome,issue)
                VALUES (%s,NULL,NULL,%s,'{}',%s,%s,'unresolved','C2.1 synthetic latest failure')''',
                (policy['institution']['directory_scope_key'],policy['institution']['directory_policy_digest'],instant,instant))
            report = qualification_report(connection,policy)
            assert report['state'] == 'withheld'
            assert report['qualifications'][0]['qualification_state'] == 'historical_withheld'
            try:
                qualify(connection,policy,raw,text)
            except ValueError as error:
                assert 'failed' in str(error)
            else:
                raise AssertionError('Latest failed directory check did not withhold qualification')
        assert snapshot(connection) == before
        print('PASS: latest unresolved directory check withholds new qualification; prior evidence remains unchanged')

        stale = copy.deepcopy(policy)
        stale['institution']['directory_native_id'] += 'withdrawn'
        try:
            qualify(connection,stale,raw,text)
        except ValueError as error:
            assert 'absent from the latest directory roster' in str(error)
        else:
            raise AssertionError('Stale directory anchor accepted')
        assert snapshot(connection) == before
        print('PASS: stale directory roster anchor rejected without changing prior evidence')

        cases = (
            ('wrong issuer', lambda p: p['reader'].__setitem__('issuing_authority','Tribunal Regional Federal da 1ª Região')),
            ('wrong act', lambda p: p['reader'].__setitem__('act_identifier','EDITAL Nº 15 TRF DA 6ª REGIÃO')),
            ('wrong date', lambda p: p['reader'].__setitem__('publication_date','2025-08-01')),
            ('wrong page', lambda p: p['reader'].__setitem__('page',213)),
            ('wrong digest', lambda p: p['reader'].__setitem__('page_digest','0'*64)),
        )
        for reason, mutate in cases:
            rejected(policy,raw,text,mutate,reason)
        assert snapshot(connection) == before
        receipt = hashlib.sha256(repr(sorted(before.items())).encode()).hexdigest()
        print(f'PASS: every iaia public table retained row snapshot SHA-256 {receipt}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
