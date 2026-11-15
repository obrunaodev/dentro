"""Separate service credentials on a dedicated PostgreSQL 16 logical-restore candidate."""
import argparse
import os
from pathlib import Path
import re
import stat

import psycopg
from psycopg import sql

OWNER = 'dentro_candidate_owner_v1'
GROUPS = {
    'dentro_candidate_runtime_v1': ('dentro_application', 'dentro_storage_runtime'),
    'dentro_candidate_migration_v1': ('dentro_storage_migrator',),
    'dentro_candidate_validator_v1': ('dentro_page_validator',),
    'dentro_candidate_maintenance_v1': (OWNER,),
}
SCRIPTS = Path(__file__).resolve().parents[1] / 'sql'


def demand(condition, message):
    if not condition:
        raise ValueError(message)


def ident_command(db, template, *names):
    db.execute(sql.SQL(template).format(*(sql.Identifier(name) for name in names)))


def secrets(directory):
    """Read four independent private secret files supplied by the candidate operator."""
    info = directory.lstat()
    demand(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and
           not info.st_mode & 0o077, 'Use a private candidate secret directory')
    values = {}
    for name in GROUPS:
        with os.fdopen(os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            demand(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
                   not info.st_mode & 0o077 and info.st_size <= 256, 'Unsafe candidate secret file')
            value = stream.read().rstrip('\n')
        demand(re.fullmatch(r'[A-Za-z0-9_-]{32,128}', value), 'Use a generated URL-safe secret')
        values[name] = value
    demand(len(set(values.values())) == len(GROUPS), 'Service passwords must be independent')
    return values


def preflight(db, database, identifier, legacy):
    actual = db.execute("""SELECT current_database(),system_identifier::text,
        current_user=session_user AND (SELECT rolsuper AND rolpassword IS NULL FROM pg_authid
        WHERE rolname=current_user),inet_client_addr() IS NULL FROM pg_control_system()""").fetchone()
    demand(actual == (database, identifier, True, True) and database.startswith('dentro_candidate_'),
           'Expected a pinned private candidate and local passwordless bootstrap owner')
    listeners = db.execute('SHOW listen_addresses').fetchone()[0].split(',')
    demand(all(host.strip() in ('127.0.0.1', '::1', 'localhost') for host in listeners),
           'Candidate must listen on loopback only')
    demand(db.execute("SHOW server_version_num").fetchone()[0].startswith('16'), 'PostgreSQL 16 required')
    demand(not db.execute("""SELECT 1 FROM pg_hba_file_rules WHERE error IS NOT NULL OR
        (type LIKE 'host%' AND auth_method NOT IN ('scram-sha-256','reject')) OR
        (type='local' AND auth_method NOT IN ('peer','reject'))""").fetchone(), 'Unsafe host authentication')
    demand(not db.execute("""SELECT 1 FROM pg_database WHERE datname NOT IN
        (current_database(),'postgres','template0','template1')""").fetchone(), 'Dedicated cluster required')
    demand(db.execute("""SELECT datdba=%s::regrole FROM pg_database WHERE
        datname=current_database()""", (legacy,)).fetchone() == (True,), 'Expected legacy database owner')
    demand(not db.execute("""SELECT 1 FROM pg_roles WHERE rolcanlogin AND
        rolname NOT IN (session_user,%s)""", (legacy,)).fetchone(), 'Unexpected login on candidate')
    demand(db.execute("SELECT oid<>session_user::regrole FROM pg_roles WHERE rolname=%s",
                      (legacy,)).fetchone() == (True,), 'Invalid legacy account')
    demand(not db.execute("""SELECT 1 FROM pg_auth_members WHERE %s::regrole IN (member,roleid)
        """, (legacy,)).fetchone(), 'Legacy role memberships need separate review')
    demand(not db.execute("""SELECT 1 FROM pg_prepared_xacts""").fetchone(), 'Prepared transactions require review')
    demand(not db.execute("""SELECT 1 FROM pg_shdepend WHERE refclassid='pg_authid'::regclass
        AND refobjid=%s::regrole AND deptype='o' AND dbid<>(SELECT oid FROM pg_database
        WHERE datname=current_database()) AND NOT (dbid=0 AND classid='pg_database'::regclass
        AND objid=(SELECT oid FROM pg_database WHERE datname=current_database()))""", (legacy,)).fetchone(),
        'Legacy ownership outside the candidate')
    demand(db.execute("""SELECT mode FROM public.observation_storage_control WHERE id=1""").fetchone()
           == ('inline_only',), 'Only an inline-only candidate may be provisioned')
    demand(not db.execute("SELECT 1 FROM pg_roles WHERE rolname=ANY(%s)", ([OWNER, *GROUPS],)).fetchone(),
           'Candidate identities already exist; refusing to replace credentials')


def fence(db, legacy):
    # Commit NOLOGIN first: terminating current sessions alone permits immediate reconnect.
    with db.transaction():
        ident_command(db, 'ALTER ROLE {} NOLOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB '
                      'NOBYPASSRLS NOREPLICATION PASSWORD NULL', legacy)
    sessions = db.execute("""SELECT pg_terminate_backend(pid,3000) FROM pg_stat_activity
        WHERE usesysid=%s::regrole""", (legacy,)).fetchall()
    demand(all(row[0] for row in sessions) and not db.execute(
        'SELECT 1 FROM pg_stat_activity WHERE usesysid=%s::regrole', (legacy,)).fetchone(),
        'Legacy connection still active; candidate remains fenced')


def provision(db, database, legacy, passwords):
    db.execute('SET LOCAL search_path TO public,pg_catalog,pg_temp')
    ident_command(db, 'CREATE ROLE {} NOLOGIN', OWNER)
    ident_command(db, 'REASSIGN OWNED BY {} TO {}', legacy, OWNER)
    ident_command(db, 'ALTER DATABASE {} OWNER TO {}', database, OWNER)
    ident_command(db, 'ALTER SCHEMA public OWNER TO {}', OWNER)
    ident_command(db, 'REVOKE ALL ON DATABASE {} FROM PUBLIC', database)
    db.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
    for script in ('page-validation-roles.sql', 'storage-write-roles.sql'):
        db.execute((SCRIPTS / script).read_text())
    for name, groups in GROUPS.items():
        # Send only a salted verifier in the DDL, including when statement logging is enabled.
        verifier = db.pgconn.encrypt_password(passwords[name].encode(), name.encode(), b'scram-sha-256').decode()
        inherit = sql.SQL('NOINHERIT') if groups == (OWNER,) else sql.SQL('INHERIT')
        db.execute(sql.SQL('CREATE ROLE {} LOGIN {} PASSWORD {}').format(
            sql.Identifier(name), inherit, sql.Literal(verifier)))
        for group in groups:
            ident_command(db, 'GRANT {} TO {}', group, name)
        ident_command(db, 'GRANT CONNECT ON DATABASE {} TO {}', database, name)
    verify_authority(db)


def verify_consumer(db, name, groups):
    # These checks use effective privileges, including column, PUBLIC and inherited ACLs.
    inserts, updates = set(), set()
    if 'dentro_application' in groups:
        inserts.update(('observation_listing_keys', 'observation_write_receipts'))
    if 'dentro_storage_migrator' in groups:
        updates.update(('observation_storage_migrations', 'observation_storage_conversions',
                        'observation_storage_reversals'))
        inserts = updates | {'observation_storage_pins', 'observation_listing_keys',
                             'observation_storage_migration_items', 'observation_storage_conversion_items',
                             'observation_storage_conversion_turns', 'observation_storage_reverse_items',
                             'observation_storage_reverse_turns'}
    rows = db.execute("""SELECT relname,has_any_column_privilege(%s,oid,'INSERT'),
        has_any_column_privilege(%s,oid,'UPDATE'),has_any_column_privilege(%s,oid,'REFERENCES')
        OR has_table_privilege(%s,oid,'DELETE,TRUNCATE,TRIGGER') FROM pg_class
        WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p') AND
        (starts_with(relname,'observation_') OR relname IN ('source_observations','application_schema_state'))
        """, (name,) * 4).fetchall()
    bad = [table for table, ins, upd, other in rows
           if (ins, upd, other) != (table in inserts, table in updates, False)]
    demand(not bad, 'Unexpected direct storage privilege for ' + name + ': ' + str(bad))
    demand(not db.execute("SELECT has_schema_privilege(%s,'public','CREATE')", (name,)).fetchone()[0],
           'Writable definer search path: ' + name)
    if 'dentro_page_validator' not in groups:
        demand(not db.execute("""SELECT 1 FROM unnest(ARRAY['page_validation_selections',
            'page_validation_decisions','page_validation_evidence','page_validation_outbox']) AS t
            WHERE has_any_column_privilege(%s,t,'INSERT,UPDATE') OR
            has_table_privilege(%s,t,'DELETE,TRUNCATE,TRIGGER')""", (name, name)).fetchone(),
            'Unexpected validation authority: ' + name)
    else:
        demand(not db.execute("""SELECT has_function_privilege(%s,
            'observation_storage_write(bigint,jsonb,jsonb,text)','EXECUTE')""", (name,)).fetchone()[0],
            'Validator has storage write authority')


def verify_authority(db):
    capabilities = {group for groups in GROUPS.values() for group in groups} | {'dentro_storage_executor'}
    # Memberships must match both ways; an extra NOLOGIN delegate could later assume owner.
    for group in capabilities:
        members = db.execute("""SELECT pg_get_userbyid(member),admin_option FROM pg_auth_members
            WHERE roleid=%s::regrole""", (group,)).fetchall()
        allowed = {name for name, groups in GROUPS.items() if group in groups}
        demand({name for name, _ in members} == allowed and not any(admin for _, admin in members),
               'Unexpected capability delegate: ' + group)
        row = db.execute("""SELECT rolcanlogin OR rolsuper OR rolcreaterole OR rolcreatedb OR
            rolreplication OR rolbypassrls OR EXISTS(SELECT FROM pg_auth_members WHERE member=r.oid)
            FROM pg_roles r WHERE rolname=%s""", (group,)).fetchone()
        demand(row == (False,), 'Unsafe capability: ' + group)
    for name, groups in GROUPS.items():
        flags = db.execute("""SELECT rolcanlogin,rolinherit,rolsuper OR rolcreaterole OR
            rolcreatedb OR rolbypassrls OR rolreplication FROM pg_roles WHERE rolname=%s""",
            (name,)).fetchone()
        demand(flags == (True, groups != (OWNER,), False), 'Unsafe login attributes: ' + name)
        assigned = db.execute("""SELECT pg_get_userbyid(roleid),admin_option,inherit_option,set_option
            FROM pg_auth_members WHERE member=%s::regrole""", (name,)).fetchall()
        demand(set(assigned) == {(group, False, groups != (OWNER,), True) for group in groups},
               'Unexpected login membership: ' + name)
        if groups != (OWNER,):
            verify_consumer(db, name, groups)
    demand(not db.execute("""SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace
        AND relkind IN ('r','p','S','v','m','f') AND relowner<>%s::regrole LIMIT 1""",
        (OWNER,)).fetchone(), 'Unexpected application relation owner')
    functions = db.execute("""SELECT oid::regprocedure::text,pg_get_userbyid(proowner),proconfig FROM pg_proc
        WHERE pronamespace='public'::regnamespace AND prosecdef""").fetchall()
    expected = {'observation_storage_write(bigint,jsonb,jsonb,text)': 'dentro_storage_executor',
                'observation_storage_fence(jsonb)': 'dentro_storage_executor',
                'observation_writer_commit_guard()': OWNER}
    demand({signature: owner for signature, owner, _ in functions} == expected,
           'Unexpected SECURITY DEFINER signature or owner')
    paths = (['search_path=public, pg_catalog, pg_temp'], ['search_path=public,pg_catalog,pg_temp'])
    demand(all(config in paths for _, _, config in functions), 'Unexpected SECURITY DEFINER search path')


def apply(dsn, database, identifier, legacy, directory):
    """Fence the obsolete login, then atomically install the reviewed candidate role split."""
    passwords = secrets(directory)
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute('SET search_path TO pg_catalog,public,pg_temp')
        db.execute("SET lock_timeout='3s'")
        db.execute("SET statement_timeout='20s'")
        demand(db.execute('SELECT pg_try_advisory_lock(456,14)').fetchone()[0], 'Concurrent provisioner')
        preflight(db, database, identifier, legacy)
        fence(db, legacy)
        # A session being drained could prepare a transaction or add another login.
        preflight(db, database, identifier, legacy)
        with db.transaction():
            provision(db, database, legacy, passwords)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('database', 'system-identifier', 'legacy-login'):
        parser.add_argument('--' + option, required=True)
    parser.add_argument('--secret-dir', required=True, type=Path)
    args = parser.parse_args()
    apply(os.environ['DENTRO_CANDIDATE_ADMIN_DSN'], args.database, args.system_identifier,
          args.legacy_login, args.secret_dir)
