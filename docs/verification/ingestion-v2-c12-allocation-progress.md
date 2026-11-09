# C12 authorization allocation: reversible decisions and rechecks

## Current status

Latest continuation: the eleven-case retrospective historical replay passed.
See `ingestion-v2-c12-historical-result.json` and
`ingestion-v2-c12-historical-validation.md`. A full physical production database
copy passed `pg_verifybackup`, but the migration/account-preservation/canary
validation on that copy did NOT run. C12 production acceptance is incomplete.
The 45-minute work limit was exceeded; this continuation stopped without a
production deployment. The stopped private copy is retained for resumption.


The requested numeric decision and evidence-removal/source-revocation rechecks
are implemented in the isolated `codex/coverage-c12` worktree. They are not
deployed. Production data, services and GPUs were not changed.

A current official institution claim can now exhaust a matching authorization
when a single owned opening PDF proves an equal immediate-vacancy quantity for
the same organization, order and role scope. The numerical decision is distinct
from a literal statement that an edital exhausts its authorization; both may
suppress the separate authorization entry through normal catalog projection.
Unknown, partial, excessive, conflicting or ambiguous counts do not exhaust it.
Multiple document/edition scopes are not summed. A second owned resource,
including an amendment that has not been downloaded yet, disables numerical
exhaustion until its relationship can be resolved. This deliberately favors
retaining an authorization over hiding it without sufficient evidence.

## What changed

- Edition projection replaces its allocation relationships from current verified
  inputs rather than accumulating permanent links. It refreshes every previously
  related authorization in the same transaction, even when no current facts or
  source context remain. The authorization flag and its evidence are cleared
  when no complete proof survives; the original authorization is retained.
- Commit checks pin current institution claims, record and source authority,
  reader revision, resource ownership/generation, extraction policy, physical
  page dependencies, edition identity and projection generation. Page facts now
  also carry a fingerprint checked under a database read lock at commit, so
  removing or changing facts between snapshot and application rejects the old
  result. A missing identity archive projects unavailable official evidence
  instead of retrying the stale identity indefinitely. Failed transactions roll back links and authorization state together.
- Additive schema version 44 adds `authorization_allocation_watches`, indexed by
  due time. Linked editions and changed authorizations are watched persistently;
  old links are enrolled in bounded batches. Watches survive relationship removal
  so later evidence can make the decision valid again.
- Every normal dispatcher turn considers at most 64 due watches. Each watch is
  due again after 60 seconds, subject to dispatcher cadence and worker backlog.
  It queues ordinary CPU projection jobs, without downloads, OCR or an AI call.
  PostgreSQL dispatchers use `SKIP LOCKED`; existing queue keys coalesce work.
  This continues when no account currently selects the source. Revoking source
  authority is different from intentionally pausing a v2 processing route;
  maintenance continues to respect route pauses.
- A retracted allocation dirties and watches the authorization too, allowing its
  published catalog record to return through its own verified source. A revoked
  authorization source itself cannot publish an entry as official evidence.

Stored evidence remains in `ingestion_page_facts`, `authorization_editions`,
`ingestion_inspection_evidence` and `authorization_quantity_claims`.
`numeric_allocation_complete` identifies the numeric proof on a relationship;
`allocation_complete` and `allocation_evidence` on the authorization workspace
are derived from its surviving proofs. This is backend behavior; no new browser
review control was added. Existing catalog publication consumes the result.

Bounded reconciliation was chosen over relying solely on change-event hooks:
it also catches deleted evidence, revoked authority and older relationships
without requiring every mutation path to emit an event.

## Validation and remaining C12 limits

Regression coverage includes equal/partial/conflicting quantities, different
role scopes, repeated runs, distinct document scopes, evidence removal,
transaction rollback, fact removal before commit, scheduler batching and
concurrent PostgreSQL dispatchers. Catalog tests also cover authorization
restoration without any selected sources.

The current-time real-evidence replay processes the archived official CGU
institution HTML and original opening PDF through CPU inspection, native
extraction and Docling. Its registry/listing transport and independent
authorization publisher are explicit fixtures. It verifies the 60/60 decision,
normal catalog suppression, retraction after publisher revocation or claim
removal, reappearance of valid claims, and a pending amendment. It does not
certify nationwide discovery or prove historical observation times.

The older historical CGU canary remains unchanged and is not claimed green.
Its ministry summary does not contain the authorized quantity, and its fixture
does not ingest the independent institution claim. A claim observed later must
not be backdated to make that historical gate pass. The last recorded run was
`Ran 1 test in 9.061s`, `FAILED (failures=1)`.

Production-copy migration/replay, live source-discovery validation, deployment,
and an honestly time-qualified historical comparison remain outside this
continuation. Pre-existing allocation links during workspace identity merges
are a separate unverified case: the current merge path does not explicitly
transfer these relationships. That unrelated merge change was not included. Therefore this change does not establish that all C12 acceptance
gates or nationwide coverage are complete.

## Continuation test receipts

CPU-only containers used explicit `--runtime=runc`, empty CUDA visibility,
2 CPU cores and 2–4 GiB memory limits. SQLite containers had no network;
PostgreSQL containers shared only the isolated test database's network namespace.
No application service, GPU consumer or host configuration was changed.

```text
SQLite allocation, fact refresh, catalog, quantities and claim backfill:
Ran 46 tests in 86.121s
OK

PostgreSQL allocation, fact refresh and catalog:
Ran 31 tests in 101.636s
OK

PostgreSQL concurrent watches and removed-fact commit fencing:
Ran 6 tests in 13.651s
OK

Removed identity archive and removed-fact fencing, SQLite:
Ran 2 tests in 4.245s
OK

Removed identity archive and removed-fact fencing, PostgreSQL:
Ran 2 tests in 5.594s
OK

Real official HTML/PDF allocation, retraction, reinstatement and pending amendment, SQLite:
Ran 3 tests in 108.199s
OK

Real official HTML/PDF allocation, retraction, reinstatement and pending amendment, PostgreSQL:
Ran 3 tests in 111.508s
OK
```

One earlier isolated SQLite layout run failed with
`CPU turn cannot checkpoint pages: lease_or_database_lost`; the sequential
CPU replay above passed. This runtime failure was not hidden by retrying inside
the test or by changing host services. An earlier catalog assertion also used
raw retained records instead of the active catalog's `visible_catalog` policy;
the corrected replay now calls that same production visibility policy.

## Earlier test receipts

```text
Full owned-PDF evidence replay:
Ran 1 test in 28.887s
OK

Focused final regression run:
Ran 63 tests in 75.597s
OK

Quantity comparison and owned-link tests:
Ran 6 tests in 1.268s
OK

Agency-page and original-PDF worker replay:
Ran 1 test in 32.798s
OK

Archive-only claim backfill, SQLite:
Ran 10 tests in 16.642s
OK

Archive-only claim backfill, isolated PostgreSQL:
Ran 10 tests in 25.837s
OK

Earlier broad isolated regression run:
Ran 183 tests in 223.450s
OK (skipped=86)

Selected PostgreSQL integration tests:
Ran 4 tests in 9.343s
OK

Historical claim timing and PostgreSQL source revalidation:
Ran 1 test in 1.878s
OK
```

All processing tests used isolated containers with CPU limits and no network;
the source PDF and official pages were previously captured fixtures.
