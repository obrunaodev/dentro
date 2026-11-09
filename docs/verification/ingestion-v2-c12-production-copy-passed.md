# C12 production-copy validation

On 9 November 2026 the C12 candidate was tested against a full, private physical
copy of the production PostgreSQL database. The copy used no host network and
the CPU test had no GPU access. The original production database was not
migrated or used for fixture writes.

The backup passed `pg_verifybackup`. After isolated recovery and clean
shutdown, `pg_checksums --check` reported:

```text
Checksum operation completed
Files scanned:   2003
Blocks scanned:  4163121
Bad checksums:  0
Data checksum version: 1
```

The guarded validator then applied the additive migration twice. The copy moved
from schema 36 to 44, and the original account cohort and private account rows
passed the validator's preservation checks. Its selected baseline counts stayed
the same across the migration. The canary ran the retained official CGU evidence
through the CPU workflow and authenticated catalog checks, including the
current-clock disposition:

```text
Ran 1 test in 49.940s

OK
```

The validator reported `migration_idempotent: true`,
`original_accounts_preserved: true`, `copy_only_quarantined_jobs: 0`, and
`canary_passed: true`. The PostgreSQL copy and its private receipts remain on
the bare metal. The isolated database container is stopped.

This completes the production-copy validation for C12. It does not prove
nationwide source coverage or validate a production deployment. The canary
uses archived official evidence and a synthetic registry/listing transport; it
is not a live-source availability test. C13's per-job backlog manifest, C14's
upgrade and rollback rehearsal, and C15's live cohort and refresh checks are
separate gates. A fresh live status must be checked at the actual deployment
date.

The alternative of declaring production ready from the eleven-case historical
replay alone was rejected because it would not exercise the existing database,
account preservation, or current-clock catalog path.
