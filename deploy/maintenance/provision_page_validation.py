"""Assign pre-created restricted PostgreSQL logins to validation runtime groups."""
import argparse
import os
from pathlib import Path


def main():
    """Provision permissions using a migration-owner URL without handling login passwords."""
    import psycopg
    from psycopg import sql
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--application-login', required=True)
    parser.add_argument('--validator-login', required=True)
    parser.add_argument('--schema', default='public')
    args = parser.parse_args()
    if args.application_login == args.validator_login:
        parser.error('Application and validator logins must differ')
    with psycopg.connect(os.environ['DATABASE_URL']) as db:
        for login in (args.application_login, args.validator_login):
            role = db.execute('SELECT rolcanlogin,rolsuper,rolcreaterole FROM pg_roles WHERE rolname=%s', (login,)).fetchone()
            if role is None or not role[0] or role[1] or role[2]:
                raise ValueError('Runtime logins must exist and be restricted')
            owned = db.execute('''SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=%s AND pg_has_role(%s,c.relowner,'member') LIMIT 1''', (args.schema, login)).fetchone()
            if owned:
                raise ValueError('Runtime login inherits table-owner privileges')
        db.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(args.schema)))
        db.execute((Path(__file__).resolve().parents[1] / 'sql/page-validation-roles.sql').read_text())
        for group, login in (('dentro_application', args.application_login), ('dentro_page_validator', args.validator_login)):
            db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(group), sql.Identifier(login)))
        for login, tables, privileges in (
            (args.application_login, ('page_validation_decisions','page_validation_selections','page_validation_evidence','page_validation_outbox'), 'INSERT,UPDATE,DELETE,TRUNCATE'),
            (args.validator_login, ('page_validation_decisions','page_validation_candidates','page_validation_policies','page_validation_evidence'), 'UPDATE,DELETE,TRUNCATE'),
            (args.application_login, ('page_validation_requirements',), 'DELETE,TRUNCATE'),
            (args.validator_login, ('page_validation_requirements',), 'DELETE,TRUNCATE'),
            (args.application_login, ('page_validation_enrollments',), 'UPDATE,DELETE,TRUNCATE'),
            (args.validator_login, ('page_validation_enrollments',), 'UPDATE,DELETE,TRUNCATE')):
            for table in tables:
                table_name = args.schema + '.' + table
                if db.execute('SELECT has_table_privilege(%s,%s,%s)', (login, table_name, privileges)).fetchone()[0]:
                    raise ValueError('Runtime login has conflicting existing table privileges')
        if db.execute("SELECT pg_has_role(%s,'dentro_page_validator','member')", (args.application_login,)).fetchone()[0]:
            raise ValueError('Application login must not inherit validator privileges')
    print('Page validation runtime permissions provisioned')


if __name__ == '__main__':
    main()
