"""Opt-in test on an empty, dedicated, peer-authenticated candidate cluster."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.postgres import PostgresRepository
from app.observation_storage import prepare_storage, store_observation

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/maintenance'))
import storage_candidate_credentials as credentials


@unittest.skipUnless(os.environ.get('ST14_EMPTY_PRIVATE_CLUSTER_SOCKET'), 'requires dedicated private cluster')
class CandidateCredentialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socket = os.environ['ST14_EMPTY_PRIVATE_CLUSTER_SOCKET']
        cls.database = 'dentro_candidate_st14'
        cls.admin = make_conninfo(host=socket, user='postgres', dbname=cls.database)
        cls.legacy = 'st14_old_shared'
        cls.old_secret = secrets.token_urlsafe(36)
        supplied = os.environ.get('ST14_PRIVATE_CANDIDATE_SECRETS')
        if supplied:
            cls.secret_dir = Path(supplied)
            cls.passwords = credentials.secrets(cls.secret_dir)
        else:
            directory = tempfile.TemporaryDirectory()
            cls.addClassCleanup(directory.cleanup)
            cls.secret_dir = Path(directory.name)
            cls.passwords = {}
        for name in credentials.GROUPS.keys() - cls.passwords.keys():
            path = cls.secret_dir / name
            path.touch(mode=0o600)
            cls.passwords[name] = secrets.token_urlsafe(36)
            path.write_text(cls.passwords[name])
        with psycopg.connect(make_conninfo(cls.admin, dbname='postgres'), autocommit=True) as db:
            # Refuse to initialize fixtures on an occupied installation.
            if db.execute("""SELECT 1 FROM pg_database WHERE datname NOT IN
                ('postgres','template0','template1')""").fetchone():
                raise ValueError('The fixture requires an empty cluster')
            if db.execute("SELECT 1 FROM pg_roles WHERE rolcanlogin AND rolname<>current_user").fetchone():
                raise ValueError('The fixture requires an empty login inventory')
            cls.identifier = db.execute('SELECT system_identifier::text FROM pg_control_system()').fetchone()[0]
            db.execute(sql.SQL('CREATE ROLE {} LOGIN SUPERUSER PASSWORD {}').format(
                sql.Identifier(cls.legacy), sql.Literal(cls.old_secret)))
            db.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(cls.database), sql.Identifier(cls.legacy)))
        cls.old_dsn = cls.dsn(cls.legacy, cls.old_secret)
        PostgresRepository(cls.old_dsn)
        cls.old = psycopg.connect(cls.old_dsn)
        cls.addClassCleanup(cls.old.close)
        with psycopg.connect(cls.admin) as db:
            cls.run_id = db.execute("""INSERT INTO source_runs(source_id,status,checked_at,result)
                VALUES('fixture','partial','2026-11-15','{}') RETURNING id""").fetchone()[0]
            cls.original = db.execute("""INSERT INTO source_observations(run_id,payload)
                VALUES(%s,'{"title":"retained"}') RETURNING id""", (cls.run_id,)).fetchone()[0]

    @classmethod
    def dsn(cls, name, password):
        return make_conninfo(host='127.0.0.1', user=name, password=password, dbname=cls.database, connect_timeout=3)

    def apply(self, identifier=None):
        credentials.apply(self.admin, self.database, identifier or self.identifier, self.legacy, self.secret_dir)

    def test_candidate_cutover(self):
        with self.assertRaisesRegex(ValueError, 'pinned private candidate'):
            self.apply('0')
        with psycopg.connect(self.admin) as db:
            db.execute('CREATE ROLE st14_unregistered_reader LOGIN')
        with self.assertRaisesRegex(ValueError, 'Unexpected login'):
            self.apply()
        with psycopg.connect(self.admin) as db:
            db.execute('ALTER ROLE st14_unregistered_reader NOLOGIN')
        self.assertEqual(self.old.execute('SELECT 1').fetchone(), (1,))
        with self.old.transaction():
            self.old.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES('inflight','ok','today','{}')")
        # The outer transaction started by SELECT is still open when the legacy login is drained.
        with psycopg.connect(self.admin) as db:
            db.execute('CREATE ROLE dentro_application')
            db.execute('GRANT UPDATE(payload_storage_generation) ON source_observations TO PUBLIC')
        with self.assertRaisesRegex(ValueError, 'Unexpected direct storage privilege'):
            self.apply()
        with self.assertRaises(psycopg.OperationalError):
            self.old.execute('SELECT 1')
        with self.assertRaises(psycopg.OperationalError):
            psycopg.connect(self.old_dsn)
        with psycopg.connect(self.admin) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM source_runs WHERE source_id='inflight'").fetchone(), (0,))
            self.assertIsNone(db.execute('SELECT to_regrole(%s)', (credentials.OWNER,)).fetchone()[0])
            db.execute('REVOKE UPDATE(payload_storage_generation) ON source_observations FROM PUBLIC')
        self.apply()
        with self.assertRaises(ValueError):
            self.apply()
        with psycopg.connect(self.admin) as db:
            db.execute('REVOKE EXECUTE ON FUNCTION observation_storage_write(bigint,jsonb,jsonb,text) FROM dentro_storage_runtime')
            for script in ('page-validation-roles.sql', 'storage-write-roles.sql'):
                db.execute((credentials.SCRIPTS / script).read_text())
                self.assertFalse(db.execute("""SELECT has_any_column_privilege('dentro_candidate_runtime_v1',
                    'source_observations','UPDATE,INSERT')""").fetchone()[0])
            credentials.verify_authority(db)
        with self.assertRaisesRegex(ValueError, 'observation_storage_pins'):
            with psycopg.connect(self.admin) as db:
                db.execute('GRANT UPDATE(owner_id) ON observation_storage_pins TO PUBLIC')
                credentials.verify_authority(db)
        self.verify_logins()
        self.verify_storage()

    def verify_logins(self):
        for name, groups in credentials.GROUPS.items():
            with self.subTest(name=name):
                with self.assertRaises(psycopg.OperationalError):
                    psycopg.connect(self.dsn(name, self.old_secret))
                for other, password in self.passwords.items():
                    if other != name:
                        with self.assertRaises(psycopg.OperationalError):
                            psycopg.connect(self.dsn(name, password))
                dsn = self.dsn(name, self.passwords[name])
                with psycopg.connect(dsn, autocommit=True) as db:
                    flags = db.execute("""SELECT rolcanlogin,rolsuper,rolcreaterole,rolcreatedb,
                        rolbypassrls,rolreplication FROM pg_roles WHERE rolname=session_user""").fetchone()
                    self.assertEqual(flags, (True,False,False,False,False,False))
                    if groups == (credentials.OWNER,):
                        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                            db.execute('SELECT * FROM observation_text_blobs')
                        db.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(credentials.OWNER)))
                        self.assertEqual(db.execute('SELECT count(*) FROM observation_text_blobs').fetchone(), (0,))
                        continue
                    PostgresRepository(dsn)
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(credentials.OWNER)))
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute('UPDATE source_observations SET payload_storage_generation=7')
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute("UPDATE source_observations SET payload='{}'")
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute("INSERT INTO source_observations(run_id,payload) VALUES(%s,'{}')", (self.run_id,))
                    self.assertEqual(db.execute("""SELECT has_table_privilege(current_user,
                        'page_validation_decisions','INSERT')""").fetchone()[0], 'dentro_page_validator' in groups)
        with psycopg.connect(self.admin) as db:
            self.assertEqual(db.execute("SELECT rolcanlogin,rolsuper,rolpassword FROM pg_authid WHERE rolname=%s",
                                        (self.legacy,)).fetchone(), (False,False,None))

    def verify_storage(self):
        runtime = 'dentro_candidate_runtime_v1'
        repo = PostgresRepository(self.dsn(runtime, self.passwords[runtime]))
        with repo.connection() as db:
            db.execute('BEGIN')
            stored = store_observation(db, prepare_storage('{"title":"new"}'), self.run_id)
            self.assertGreater(stored.observation_id, self.original)
        with psycopg.connect(self.admin) as db:
            self.assertEqual(db.execute('SELECT run_id,payload FROM source_observations WHERE id=%s',
                                        (self.original,)).fetchone(), (self.run_id,'{"title":"retained"}'))
            self.assertEqual(db.execute('SELECT mode,revision FROM observation_storage_control').fetchone(), ('inline_only',0))
