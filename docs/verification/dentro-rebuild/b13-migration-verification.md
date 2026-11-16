# B1.3 PostgreSQL migrations · 2026-11-16

**Verified locally on both PostgreSQL 16.16 databases.** Sol Low implemented the [explicit migration command](../../../rebuild/migrations/README.md). Sol High independently checked ordinary CLI runs, preservation, failure cases and simultaneous callers. The existing isolated B1.1 database services and B1.2 shell stayed running.

## Scope and ownership

The foundation creates `public.dentro_app_schema_migrations` in `dentro_vps` and `public.dentro_iaia_schema_migrations` in `dentro_iaia`. Each ledger records version, filename, SHA-256 and installation timestamp. Migration 0001 adds its authority-specific SQL comment to the ledger. The two public object prefixes live in physically separate databases; no new PostgreSQL schema or broader privilege was required.

The runner uses the pinned existing psycopg runtime image, one corresponding application secret and one database network per invocation. It checks the actual database, role and PG major version before DDL. API startup does not run migrations. No account, catalog, queue or transfer domain schema is introduced. Retained test tables are explicitly synthetic fixtures.

The manifest must contain contiguous versions starting at 0001. Applied names/checksums must match an exact manifest prefix. A transaction-scoped advisory lock serializes history checks, initial ledger creation and the complete pending batch. DDL and ledger inserts commit together. Files are trusted reviewed SQL restricted to one supported transactional statement each. The extended query protocol rejects multiple statements; explicit transaction control is rejected before execution.

Alembic or a separate privileged schema owner were considered. Existing psycopg and public-schema grants cover this foundation without adding a dependency or credential. Later migrations must append versions and preserve the immutable applied files.

## Actual verification

- Author installed and repeated the shipped migration for both authorities. Independent CLI runs observed app already applied, and iaia `applied=1 total=1` followed by `applied=0 total=1`.
- Parent ran the ordinary CLI twice on each final namespace and observed:

```text
PASS: app migrations applied=0 total=1
PASS: app migrations applied=0 total=1
PASS: iaia migrations applied=0 total=1
PASS: iaia migrations applied=0 total=1
```

- Both real runtime suites compared retained public fixture rows and synthetic owner/citation/binary rows before/after. Sol High separately compared original B1.1 byte snapshots and two synthetic private-reference rows per database; all remained unchanged.
- A pending CREATE followed by failing SQL rolled back both earlier DDL and ledger inserts. A fresh isolated test prefix also rolled back its first ledger and earlier DDL on first-install failure.
- Changed checksums/filenames, gaps, removed manifest entries, explicit COMMIT and a multiple-statement transaction escape were rejected. No failed-probe table remained.
- Missing DSN, SQLite DSN, wrong database identity, caller timeout override, missing secret and unreachable PG failed with sanitized exit 1 and no database fallback.
- Two first-install sessions against an isolated test prefix both succeeded: one applied three migrations, the second applied zero. Each version and fixture row occurred once. Two additional repeat callers were observed waiting on the same advisory lock and completed without history changes.
- Normal CLI lock contention failed within 3.914 seconds on app and 3.930 seconds on iaia, then succeeded after release. These timings are observations from this run.
- Parent ran manifest regressions in the pinned runtime: `Ran 2 tests in 0.006s`, followed by `OK`. The real runtime tests and independent adversarial harness supply the SQL/concurrency evidence above.
- The shell still returned HTTP 200 with `{"status":"ready","database":"postgresql"}`. All 47 pre-existing container IDs, running states, start times and restart counts matched the baseline. No database, API, network or worker was restarted.

## Reproduce

Run each command twice, retaining the same manifest and external secret:

```sh
python3 rebuild/migrations/run.py --namespace app --password-file /tmp/dentro-b11-review20261116-2/vps/app_password
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
```

Use each command's `--verify` option for the additive isolated runtime regressions. It retains `b13_user_reference_fixture`, checks existing rows, and leaves failed DDL rolled back. Independent `review_b13_*` fixtures remain preserved in both databases; no DROP, TRUNCATE or cleanup was performed. The independent harness is `/tmp/dentro-b13-review-harness.py`, with original row snapshots under `/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-b13-review-bh5h6fte`.

## Final reviewed SHA-256

| File under `rebuild/migrations` | SHA-256 |
|---|---|
| `migrate.py` | `3f6fe52a52251141f7883b2394291ab040613f03ff2b36d6a25bfc119ce5123f` |
| `run.py` | `30de2c6910f1cbd254eafe358f99f103afd6cf12fc15bad6c216aa94d75adbd9` |
| `test_migrations.py` | `79323f07cd46bf7b4208ea197f34fd789ead3f59151ff2b17a6a529c4c223864` |
| `verify_runtime.py` | `48a6c7f2b3224727a681f327ebb87008016f943f8ad7eb73e1399b894de2ac75` |
| `README.md` | `66cbea7c7f3f84c03a8e6255ab462d2679993271b057d291f955a73f9c6f8f76` |
| `app/0001_foundation.sql` | `70f7a6e1e681c3f29994059d9809156ca3ec3a49ef4d8832d8cdce4ad755004d` |
| `iaia/0001_foundation.sql` | `6ac4991ada3b4b14d4a3e34496ff5b33c20d7ece74d983b6f95e111ec863ed23` |

B1.3 completed within the 45-minute cap. This closes B1's local foundation gate. Business schemas, synthetic catalog delivery (B2), object storage (B3), restoration and actual host deployment retain their own acceptance work. There are no automatic down migrations or rollback of already committed migration versions.
