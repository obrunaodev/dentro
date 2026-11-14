# PostgreSQL for development and tests

The API, scheduler, workers and controlled extraction processes require PostgreSQL. Missing `DATABASE_URL` is a configuration error; it never creates `development.sqlite3`. The shared repository implementation has no storage constructor. Only `PostgresRepository` is selected at runtime.

Start a separate local PostgreSQL instance when ready; these commands are not part of an automatic deployment:

```sh
export DENTRO_POSTGRES_PASSWORD='CHANGE_ME'
docker compose -p dentro-development -f compose.postgres.yaml up -d
export DATABASE_URL='postgresql://dentro:CHANGE_ME@127.0.0.1:55432/dentro_development'
PYTHONPATH=backend python -m app.bootstrap_registry
PYTHONPATH=backend python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Replace `CHANGE_ME` with a private development password, URL-encoding special characters in the connection URI. The database port binds only to loopback. The project-scoped volume retains development data. The existing full-service Compose deployment continues to require its own PostgreSQL URI.

Integration tests require an explicitly separate database; never use the development or production application database:

```sh
DENTRO_POSTGRES_DATABASE=dentro_test DENTRO_POSTGRES_PORT=55433 \
  docker compose -p dentro-tests -f compose.postgres.yaml up -d
export DENTRO_TEST_DATABASE_URL='postgresql://dentro:CHANGE_ME@127.0.0.1:55433/dentro_test'
PYTHONPATH=backend:backend/tests python -m unittest test_postgresql_runtime test_scheduler -v
```

`postgres_fixtures` gives every file-looking fixture label a private PostgreSQL schema; those labels do not create SQLite files. Reopening a label retains its schema. Fixture imports never fall back to the application's `DATABASE_URL`. An isolated API/reference namespace is initialized inside the test database when needed, and only the test process's environment is changed. Schemas remain in this disposable database for diagnostics; recreate only the **test** instance between large batches if storage is constrained.

For full discovery, use the same explicit test URL:

```sh
PYTHONPATH=backend:backend/tests python -m unittest discover -s backend/tests -v
PYTHONPATH=backend python -m unittest discover -s tests -v
```

Historical fixture class names may still mention SQLite; their regular application-store factory now returns PostgreSQL. SQLite remains solely as an explicit legacy-file adapter or artifact format: frozen M01 manifests, saved replay caches and old databases being imported. Those files are not runtime stores. No existing manifest or old database is automatically rewritten, deleted or imported.

For an explicit read-only old-database preview, use `python -m app.ingestion_migrate --legacy-sqlite /absolute/path/old.sqlite preview`. Mutating maintenance commands require PostgreSQL. `app.migrate_sqlite` remains the explicit data-import tool; it is not an application fallback. Do not remove the legacy files until their separately verified migration and retention requirements are satisfied.
