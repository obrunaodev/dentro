# C12 historical replay and production-copy checkpoint

## Status

Historical processing acceptance passed for all eleven audited cases, using the
unchanged 6 November 2026 effective-date expectations. This is explicitly a
retrospective reconstruction with later knowledge, not proof that the crawler
had captured every source before that date. No observed claim timestamp was
backdated; the refreshed CGU replay also records actual listing receipt times.
The older baseline expected/observed/result files were not overwritten.

Production validation is NOT complete. A full approximately 32 GiB physical
production database copy passed PostgreSQL `pg_verifybackup`. The candidate
migration, preservation of original account data and authenticated API canary
have NOT run on that copy. Its credentials and full data remain private on the
bare metal; they were not copied into this repository.

The 45-minute limit was exceeded. Work stopped and both isolated validation
databases were stopped. Production services and shared GPU configuration were
not stopped, changed or deployed. Other checkout drafts were not edited.

## Implemented changes

- Projection has separate optional effective-date and knowledge clocks for
  retrospective replay. Normal workers retain their existing single current
  clock. Earlier/naive knowledge clocks are rejected; current claim dependencies
  are checked against the same knowledge cutoff at commit.
- The CGU canary ingests the retained ministry title/summary, official institution
  HTML and original opening PDF through the actual CPU workers. It checks strict
  quantity-observation cutoff, retrospective allocation, current-time allocation,
  authenticated catalog visibility and unchanged observation timestamps.
- The full sample runner replays every case, including IFMG, authorizations,
  closed contests, homologated contests and the temporary-selection exclusion.
  The comparator preserves the explicit retrospective label and knowledge time.
- An intermittent PDF failure was reproduced: the watchdog's `verify_lease`
  attempted `BEGIN IMMEDIATE` while a healthy writer held SQLite's reserved
  write lock. PostgreSQL observation also unnecessarily requested a row lock.
  The watchdog now only reads authoritative routing/job/physical-turn ownership.
  Result commits retain the existing exclusive lease checks. Revoked and expired
  leases still stop processing. Longer lock timeouts were rejected because they
  retain unnecessary contention and delay detecting genuine ownership loss.
- `tools/validate_c12_production_copy.py` is prepared, with guard and privacy-hash
  regression coverage. Its actual production-copy execution remains UNVERIFIED.

## Verified receipts

```text
Full eleven-case historical runner:
{"gate": "passed", "verified_cases": 11}

Watchdog contention reproduction before fix:
sqlite3.OperationalError: database is locked
Ran 1 test in 2.280s
FAILED (errors=1)

Watchdog, comparison and clock boundary regressions after fix:
Ran 22 tests in 51.003s
OK

Final clock, real PDF, privacy-hash, watchdog, comparison and catalog regressions:
Ran 34 tests in 79.683s
OK

Full production database backup:
pg_basebackup: base backup completed
backup successfully verified
backup_manifest SHA-256:
581e80d9b172523611af706281582236cd9942e8982204156c138e79209136ce
```

A logical export was abandoned because expanding compressed historical payloads
was too slow. Its partial `production.dump` is NOT a valid validation input.
The verified physical copy replaces that attempt.

## Exact retained state

- Clean candidate worktree: `/private/tmp/dentro-c12-coverage`.
- Remote candidate files: `/tmp/dentro-c12-final-20261108`.
- Remote public test receipts: `/tmp/dentro-c12-final-20261108-out`.
- Private copied database and verification marker:
  `/tmp/dentro-c12-production-20261108/physical` and `verified-copy.json`.
- Private client environment: `physical.env` in that same private directory;
  do not print or commit it.
- Full copy container: `dentro-c12-physical-validation`, STOPPED, not removed.
- Smaller regression database: `dentro-c12-production-validation`, stopped and
  automatically removed; it contained no production data.
- Physical backup verifier: `dentro-c12-backup-verifier`, stopped.

To complete the remaining validation, engineering must start only the private
copy container and run the prepared validator with its isolated network
namespace, private environment, `/validation` marker mount, candidate source,
CPU model cache and private output mount. The validator must not be pointed at
production. It requires `DENTRO_C12_ISOLATED_COPY=1` and loopback PostgreSQL.
It validates additive/idempotent migration, unchanged original private account
rows, a full authenticated C12 CPU canary, and explicit copy-only queue isolation.
Do not claim C12 production acceptance or a deployment until that run passes.
