"""Reproduce source-isolated reconciliation failures in a rollback-only transaction."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg import sql

from rebuild.institutions.directory_report import report
from rebuild.institutions.directory_store import reconcile
from rebuild.institutions.test_directories import fixture_html, fixture_packet, fixture_policy


def table_versions(connection):
    # xmin + ctid detects even identical UPDATEs without loading multi-megabyte retained bodies.
    names = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    return {name:connection.execute(sql.SQL('SELECT ctid::text,xmin::text FROM {} ORDER BY ctid').format(
        sql.Identifier('public',name))).fetchall() for (name,) in names}


def interleaved_scopes(conn, t):
    a,b = fixture_policy(),fixture_policy('synthetic-two')
    original = fixture_html([('/house','House First'),('/court','Court B'),('/court-alt','Court C')])
    renamed = fixture_html([('/house','House Renamed')])
    first = reconcile(conn,fixture_packet(a,original,t),a)
    second = reconcile(conn,fixture_packet(b,original,t+timedelta(minutes=2)),b)
    middle = fixture_packet(a,renamed,t+timedelta(seconds=5))
    change = reconcile(conn,middle,a)
    assert first['members']==3 and second['members']==3 and change['members']==1
    r=report(conn,a,True)
    absent = r['absent_since_prior_observation']
    assert r['families']['court']['status']=='missing_from_listing' and len(absent)==2
    assert any(x['native_id'].endswith('/court') for x in absent) and all(x['last_seen_revision']==first['revision'] for x in absent)
    limited = report(conn,a,omission_limit=1)
    assert limited['omissions_truncated'] and limited['absent_since_prior_observation']==absent[:1]
    old_id = conn.execute('SELECT institution_id FROM public.dentro_iaia_directory_member WHERE revision=%s AND name=%s',
                          (first['revision'],'House First')).fetchone()[0]
    assert r['last_observed_rows'][0]['institution_id']==old_id and r['last_observed_rows'][0]['name']=='House Renamed'
    assert report(conn,b)['last_observed']['revision']==second['revision']
    for seconds in (0,5):
        try:
            reconcile(conn,fixture_packet(a,original,t+timedelta(seconds=seconds)),a)
        except ValueError as error:
            assert 'Stale or overlapping' in str(error)
        else:
            raise AssertionError('Stale scope revision accepted')
    return a,original,middle,change['revision']


def unresolved_and_reappearance(conn,a,original,middle,revision,t):
    previous = table_versions(conn)['dentro_iaia_directory_member']
    broken = fixture_packet(a,'<html><body>Loading...</body></html>',t+timedelta(seconds=10))
    tie = dict(middle, outcome='capture_timeout')
    del tie['document']
    assert '45-second deadline' in reconcile(conn,tie,a)['issue']
    assert not reconcile(conn,middle,a)['material_changed']
    assert report(conn,a)['state']=='unresolved'
    failure = reconcile(conn,broken,a)
    assert failure['outcome']=='unresolved' and failure['revision'] is None and failure['document_digest']
    assert reconcile(conn,middle,a)['material_changed'] is False
    missing = report(conn,a,True)
    assert missing['state']=='unresolved' and missing['last_observed']['revision']==revision
    assert missing['families']['court']['status']=='unresolved' and missing['families']['court']['last_observed_status']=='missing_from_listing'
    unavailable = reconcile(conn,fixture_packet(a,None,t+timedelta(seconds=12)),a)
    assert unavailable['outcome']=='unresolved' and unavailable['document_digest'] is None
    back = reconcile(conn,fixture_packet(a,original,t+timedelta(seconds=20)),a)
    assert back['material_changed'] and not back['revision_created']
    assert not report(conn,a)['absent_since_prior_observation']
    assert table_versions(conn)['dentro_iaia_directory_member']==previous


def policy_change(conn,a,t):
    newer = deepcopy(a)
    newer['compare'].append('new_family')
    newer['url']='https://replacement.example.gov.br/list'
    pending = report(conn,newer)
    assert pending['state']=='policy_pending_recheck' and pending['families']['new_family']['status']=='policy_pending_recheck'
    assert pending['previous_policy_families']['court']['status']=='historical'
    failure = reconcile(conn,fixture_packet(newer,None,t+timedelta(seconds=25)),newer)
    pending = report(conn,newer)
    assert failure['outcome']=='unresolved' and pending['latest_attempt']['source_url']==newer['url']
    assert pending['last_observed']['source_url']==a['url']
    fresh = fixture_packet(newer,fixture_html([('/another','Unknown category')]),t+timedelta(seconds=30))
    reconcile(conn,fresh,newer)
    r=report(conn,newer)
    assert not r['absent_since_prior_observation'] and r['families']['court']['status']=='unresolved_classification'


def late_failure(conn,policy,t):
    source = fixture_packet(policy,fixture_html([('/new','House Late')]),t+timedelta(seconds=40))
    conn.execute("""ALTER TABLE public.dentro_iaia_directory_check ADD CONSTRAINT c13_probe_late_receipt
        CHECK (scope_key <> 'synthetic-late') NOT VALID""")
    before = table_versions(conn)
    try:
        reconcile(conn,source,policy)
    except psycopg.errors.CheckViolation as error:
        assert error.diag.constraint_name == 'c13_probe_late_receipt'
    else:
        raise AssertionError('Late failure was not exercised')
    assert table_versions(conn)==before


def verify(connection):
    """Verify independent watermarks, history, failure visibility and atomic rollback."""
    if not isinstance(connection,psycopg.Connection):
        raise ValueError('An isolated PostgreSQL connection is required')
    before = table_versions(connection)
    with connection.transaction(force_rollback=True):
        t = datetime.now(timezone.utc)-timedelta(minutes=4)
        a,original,middle,revision = interleaved_scopes(connection,t)
        print('PASS: independently dated scopes, stable rename identity, historical omissions and stale/overlap rejection')
        unresolved_and_reappearance(connection,a,original,middle,revision,t)
        print('PASS: unresolved refresh survives older replay; reappearing members reuse historical revision without rewrites')
        policy_change(connection,a,t)
        print('PASS: changed rules and source URL expose pending families; prior-policy members do not become omissions')
        late_failure(connection,fixture_policy('synthetic-late'),t)
        print('PASS: late receipt failure rolls back exact body, material revision and members')
    assert table_versions(connection)==before
    print('PASS: rollback-only probes leave every public table row version unchanged')
