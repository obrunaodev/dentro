"""Real PostgreSQL fixtures; file-looking labels identify schemas and never create SQLite files."""
import json
from contextlib import contextmanager
import os
import re
from pathlib import Path
import tempfile
from threading import RLock
import uuid

from app.postgres import PostgresRepository,require_database_url

_lock=RLock()
_schemas={}
_application_url=None


def new_test_url():
    """Allocate an isolated schema only through the explicitly configured test database."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    base=os.environ.get('DENTRO_TEST_DATABASE_URL')
    if not base:raise RuntimeError('DENTRO_TEST_DATABASE_URL is required; integration tests use PostgreSQL')
    require_database_url(base)
    schema='fixture_'+uuid.uuid4().hex
    with psycopg.connect(base,autocommit=True) as db:
        db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    options=conninfo_to_dict(base).get('options','')+' -csearch_path='+schema
    return make_conninfo(base,options=options)


def bootstrap_test_runtime():
    """Initialize one isolated API/reference namespace without inheriting a live DATABASE_URL."""
    global _application_url
    with _lock:
        if _application_url is not None:return _application_url
        from app.bootstrap_registry import import_registry
        url=new_test_url();repo=PostgresRepository(url)
        directory=Path(__file__).parents[1]/'reference_data'
        with tempfile.TemporaryDirectory(prefix='test-reference-') as folder:
            for name in ('official_sources.json','it_research.json','research_manifest.json','coverage_policy.json'):
                value=json.loads((directory/name).read_text())
                if name=='official_sources.json':value['sources']=[]
                (Path(folder)/name).write_text(json.dumps(value))
            import_registry(repo,folder)
        os.environ['DATABASE_URL']=url
        _application_url=url
        return url


class PostgreSQLFixture(PostgresRepository):
    """Reopen a fixture label in its private schema; require PostgreSQL rather than silently skipping."""
    def __init__(self,label):
        if not isinstance(label,(str,Path)) or not str(label):raise ValueError('A fixture identity is required')
        base=os.environ.get('DENTRO_TEST_DATABASE_URL')
        if not base:raise RuntimeError('DENTRO_TEST_DATABASE_URL is required; integration tests use PostgreSQL')
        bootstrap_test_runtime()
        text=str(label)
        with _lock:
            if text.startswith(('postgres://','postgresql://')) or '=' in text and not Path(text).is_absolute():
                from psycopg.conninfo import conninfo_to_dict
                expected,actual=conninfo_to_dict(base),conninfo_to_dict(text)
                if any(actual.get(key)!=expected.get(key) for key in ('host','hostaddr','port','dbname')):
                    raise ValueError('Fixture reopen must use the configured isolated test database')
                if not re.search(r'search_path=[a-z][a-z0-9_]*_[0-9a-f]{32}(?:\s|$)',actual.get('options','')):
                    raise ValueError('Fixture reopen requires a private test schema')
                url=text
            else:
                key=(os.environ['DENTRO_TEST_DATABASE_URL'],str(Path(text).absolute()))
                if key not in _schemas:_schemas[key]=new_test_url()
                url=_schemas[key]
            super().__init__(url)
        self.path=text


class FrozenPostgreSQLFixture:
    """Hold a real read-only snapshot for sequential manifest capture and source verification."""
    def __init__(self, repo):
        if not isinstance(repo,PostgresRepository):raise TypeError('A PostgreSQL fixture repository is required')
        import psycopg
        from app.postgres import row_factory
        self._raw=psycopg.connect(repo.database_url,row_factory=row_factory)
        try:
            self._raw.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            self._raw.execute('SELECT txid_current_snapshot()')
        except Exception:
            self._raw.close()
            raise

    @contextmanager
    def connection(self):
        """Reuse the same immutable view without committing between manifest batches."""
        from app.postgres import Connection
        yield Connection(self._raw)

    def close(self):
        """Release the read-only transaction after this fixture's final verification."""
        self._raw.close()
