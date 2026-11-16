# C3.2 bounded overlapping-date discovery — author verification

Implemented locally, backend only, with no browser interface, deployment or live-source acceptance claimed. The [module guide](../../../rebuild/listings/README.md#bounded-overlapping-observations-c32) records configuration, enrollment, update and provenance semantics. C3.3 aliases remain untouched.

A per-check observation key and explicit bounded daily calendar window produce a fresh C3.1 scan, while restarts reuse that exact observation and its complete-page cursor. One additive iaia migration, 0026, stores immutable durable edition payload versions separately from scan observations. Durable edition identity includes source, listing and native edition ID, so original and extra editions on the same date remain distinct. Atomic page commit retains raw bytes and every ordered item observation and inserts a version only for a previously unseen identity/payload combination. Changed metadata is retained as a new version; no mutable current-version selection or extraction policy is implied. Existing C3.1 rows are not backfilled: their first C3.2 check is initial durable enrollment, not guaranteed zero-new-version reuse.

Tests used actual PostgreSQL app connections to the existing isolated `dentro-rebuild-b11-review20261116b-iaia_database` runtime and the pinned image in `check.sh`. Source fetching alone is synthetic. The synthetic DOM-shaped daily fixture first observes the original edition on November 9 in the November 8–10 window. After that scan completes, it adds a distinct extra edition for November 9. The November 9–11 observation commits both on its first page, interrupts before the next page, verifies lost-ack replay inserts zero versions, then resumes through a new PostgreSQL connection. A fresh observation of the unchanged window creates zero new versions; exactly two durable edition versions remain, and retained raw-body hashes match. The existing C3.1 tests also verify failure before commit, late SQL rollback, concurrent worker fencing and terminal replay. The rollback assertion includes durable versions, not just page/item/cursor rows.

Other regressions verify changed metadata produces two retained versions of one native identity; reappearance of old bytes creates no new version; another source's identical ID remains independent; clipped date bounds, malformed dates, future bounds, empty intersection, invalid observation keys, zero/oversized/bool lookbacks, missing template placeholders and tampered date sequences fail validation. The retained real DOM response test still passes, but no live daily polling or source coverage was exercised.

This module has no extraction queue or scheduler. `new_versions=0` proves unchanged fixture observations produce no new durable discovery versions. There are no extraction scheduling calls here for either changed or unchanged items; this is not a verified integration with a real extraction queue. Fresh observations still retain new page/item provenance rows by design. Backdated editions outside the configured overlap require an explicitly deeper bounded check; no automatic deeper reconciliation is implemented.

Exact commands and observed output:

```text
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
PASS: iaia migrations applied=1 total=26

sh rebuild/listings/check.sh
Ran 10 tests in 0.454s
OK

python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --verify
PASS: iaia migrations applied=0 total=26
PASS: iaia migrations applied=0 total=26
PASS: all existing public fixture and private-reference rows unchanged
PASS: failed pending batch rolls back prior DDL and ledger inserts
PASS: changed applied checksum rejected
PASS: changed applied filename rejected
PASS: missing pending version rejected
PASS: explicit transaction control rejected
PASS: multiple-statement transaction escape rejected by PostgreSQL
PASS: two concurrent migration callers wait and serialize without ledger changes
PASS: missing PostgreSQL DSN fails without database fallback
PASS: iaia retained row snapshot SHA-256 268b0c5d4e5779c219599e063a2126a78ec4bb4c175aea51a629ab8529eb326c

git diff --check
[exit 0; no output]
```

Strongest alternative considered: update one mutable latest edition row and enqueue each detected metadata change. Rejected because immutable payload versions preserve correction/reappearance history and avoid claiming extraction scheduling before that integration exists. A narrower material-metadata digest can be introduced only with a supported adapter contract; this card conservatively hashes the entire canonical item payload.

No dependencies, historical migrations, legacy backend drafts, service settings, SSH, GPU configuration or C3.3 routes were changed. Database tests remove their own synthetic scan/version rows and retain existing evidence. No commit was created by the implementation worker.
