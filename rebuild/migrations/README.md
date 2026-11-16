# B1.3 PostgreSQL migration foundation

This is a separate, explicit migration command, with no browser interface or API
startup wiring. Each invocation receives only its own application password file
and joins only its existing B1.1 database network. No administrator credential,
other-host credential, new dependency, image download or database restart is used.
The runner pins the already installed B1.2 API runtime by local image ID.

The app authority uses `public.dentro_app_schema_migrations` in `dentro_vps`;
iaia uses `public.dentro_iaia_schema_migrations` in `dentro_iaia`. These are distinct
object prefixes in physically isolated databases, not new PostgreSQL schemas.
B1.1 grants CREATE only inside public, so no privilege expansion is required.
The history ledger is the entire foundation schema: version, filename, SHA-256
and installation timestamp. Migration 0001 attaches its authority-specific SQL
comment to that ledger. No account, catalog, queue or transfer tables exist here.

```sh
python3 rebuild/migrations/run.py --namespace app --password-file /tmp/dentro-b11-review20261116-2/vps/app_password
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
```

Repeat either command unchanged to verify zero pending migrations. Supply
`--instance` only for a separately bootstrapped B1.1 candidate with matching names.
The secret must be an owner-only file; it is mounted read-only and never printed.
Both roles are the existing non-superuser B1.1 application roles. Their database
identity and PostgreSQL major version 16 are verified before migration DDL.

`migrate.py --namespace app|iaia` can also run inside an equivalent reviewed
runtime. It requires `DATABASE_DSN` containing exactly host, port 5432, dbname and
user, plus `DATABASE_PASSWORD_FILE`. Missing or invalid PostgreSQL configuration
fails; there is no SQLite or alternate database fallback. Connection establishment
has a two-second timeout, each statement five seconds, lock acquisition three
seconds, and an idle transaction ten seconds. A batch with many statements may
take the sum of these finite statement budgets.

## Immutable manifest and transaction rules

Each authority owns its own manifest directory. Versions start at 0001 and are
contiguous; names follow `0001_description.sql`. Hashes cover original UTF-8 bytes,
including comments and line endings. Applied filename/checksum changes, removed
applied versions, duplicates and version gaps fail before pending DDL runs.
Append new migrations; never rewrite an applied one. Deployment must distribute
code and manifest bytes together.

Migrations are reviewed trusted code, restricted to **one transactional SQL
statement per file**. Supported first commands are CREATE, ALTER, COMMENT, INSERT,
UPDATE, DELETE and SELECT, with optional leading `--` line comments. Transaction
control is rejected. PostgreSQL's extended-query protocol rejects multiple
statements, including a hidden COMMIT after an otherwise supported statement.
Commands such as CREATE INDEX CONCURRENTLY cannot run in this transaction and
fail safely. This is a migration discipline, not a sandbox for untrusted SQL;
reviewed functions and SQL must not intentionally mutate the ledger or change
connection transaction settings.

A transaction-scoped advisory lock (app 1313001, iaia 1313002) serializes callers
before even ledger creation. The complete applied history must be an exact prefix
of the manifest. All pending DDL and history inserts commit in one transaction;
a failed pending statement rolls the entire batch back. No down migrations or
automatic rollback of committed migrations are provided.

`--directory` on migrate.py selects an explicit reviewed manifest for isolated
regression probes; normal deployment uses the shipped authority directory.

## Verification

```sh
python3 rebuild/migrations/run.py --namespace app --password-file /tmp/dentro-b11-review20261116-2/vps/app_password --verify
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --verify
```

The verifier retains one synthetic owner/citation/byte fixture named
`public.b13_user_reference_fixture`. It snapshots all existing public table rows
without printing their values, applies twice, checks row preservation, and probes
batch rollback, checksum/filename conflicts, missing versions, explicit COMMIT,
multiple-statement escape and missing DSN. Two actual PostgreSQL connections wait
on the same advisory lock before both repeat the migration successfully. Temporary
failed-DDL tables are rolled back; no DROP, TRUNCATE or fixture cleanup runs.
The sequential runtime test orchestration intentionally stays together so the
before/after snapshot and failure-probe ordering remain directly reviewable.
Run manifest unit tests in the same runtime with
`python -B -m unittest discover -s /migrations -p 'test_*.py' -v`.

Alternative considered: add Alembic or a dedicated privileged schema-owner role.
The existing psycopg runtime and public-schema grants provide the required small
transactional foundation without a package installation or credential expansion.
Production schema domains, restore/cutover rehearsals and later delivery features
remain their respective cards' work.
