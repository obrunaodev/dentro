# P09 — Verified retirement CLI and maintenance status

**Complete locally: implemented and regression-tested; not deployed.** Baseline `f106dba`, worktree `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. First recorded execution clock: 14 November 2026, 09:14:30 BRT. Final test results recorded at 09:24:54 BRT, within the 45-minute limit. No live database, running application service, GPU consumer, other draft, dependency or image was changed.

## Implemented contract

The real entry point remains `python -m app.ingestion_migrate`. New `retirement-preview` and `retirement-status` commands are read-only. `retire-jobs` accepts the P06 owner-registered manifest ID and repeatable P07 candidate-to-obligation IDs. It invokes the existing P08 retirement engine for one bounded batch. `--resume` requires an existing proof-bound plan; it cannot create a new plan accidentally. There is no force or exclusion bypass.

Reason-only invocation now exits 2 before connecting, with an instruction naming `--registration-id`, the P07 `--continuity` inputs and read-only preview. Completed registration remains authenticated against its retained manifest, exact digest, snapshot and membership. New, unrelated or unsupported queue rows are not absorbed.

The retirement connection deliberately skips the normal schema-initializing constructor. Every transaction checks the existing schema fingerprint and all declared ingestion-version markers under the shared form of the constructor's migration lock. Old, future, incomplete and absent schemas stop before mutation; there is no implicit upgrade. The fingerprint computation was extracted without changing its script concatenation or digest semantics. No migration version was allocated.

Preview does not call assessment, stage continuity or write an authorization receipt. It reports saved progress and explicitly says proofs have not been revalidated. Apply still revalidates actual permissions, routes, originals and destination continuity in P08's atomic cancellation transaction. Its counters distinguish examined, replacement-proven/retired, pending, deferred and failed operations; unsupported exclusion is null rather than a fabricated zero. Unknown selected kinds are listed. A proven replacement can still have pending processing, so the replacement counter does not claim extraction or catalog publication has finished.

Failures exit 2 with a separate JSON error on stderr. Raw database/filesystem diagnostics, reason strings, credentials, document bodies and proof payloads are not printed. If reporting fails after a commit, the same migration ID can be retried safely; the operator documentation explains that an absent success response does not prove rollback.

These controls exist only in the backend maintenance CLI. They add no browser interface, change no active route ownership, and do not approve the wider ingestion release.

## Acceptance evidence

All new cases execute real CLI subprocesses against isolated PostgreSQL namespaces; no internal functions or proof outcomes are mocked.

| Gate | Verified evidence |
| --- | --- |
| Read-only preview/status | Protected jobs, routes, registered manifests, selections, obligations, journals, plans and schema records remain byte-for-byte equal as row values. |
| Completed verified selection only | Unregistered IDs, corrupted manifests, foreign candidates and unknown obligations refuse without writes; existing P08 manifest tests remain passing. |
| Current evidence and budgets | Revoked permission defers without cancellation; successful apply/resume preserves the destination's retry allowance, attempt counts, backoff and generations. |
| Bounded and idempotent resume | Two one-member CLI batches, separate process lifetimes and another retry retire two members once; later user/profile writes, the representative and unrelated queued work survive. |
| Deferred candidates behind cursor | Missing obligation defers without changing the original job; a later resume with its valid obligation completes it. |
| Old command and old plans | Reason-only fails even with an unreachable database URL; a historical broad plan cannot resume as a new proof-bound plan. |
| Schema mismatch before mutation | Fingerprint mismatch, future markers, missing nonlatest markers, an empty namespace and concurrent exclusive schema maintenance all fail without initializing or changing the database. |
| Failure evidence and redaction | An actual PostgreSQL trigger error containing a password/document-body marker causes full rollback and a sanitized failure response. |
| Dynamic membership and reporting | Unsupported kinds remain visible and deferred; duplicate proof entries, malformed mappings, invalid batch bounds and prefixed migration names fail safely. |
| Inherited P08 safety | PostgreSQL races, late revocation/provenance checks, runtime-role restrictions, atomic journal/cursor rollback and explicit legacy-file compatibility remain passing. |

Final outputs, verbatim:

```text
Ran 34 tests in 41.607s

OK
```

```text
Ran 51 tests in 31.798s

OK
```

The second batch contains 39 existing proof-retirement tests, 11 PostgreSQL-runtime tests and one repeated CLI bounds test after a final message clarification. Total: **84 distinct tests, 85 executions, zero failures, errors or skips**. Existing migration tests already rejected reason-only retirement after P08; those stronger assertions were retained and all 16 passed. New CLI acceptance coverage adds 18 tests. The full application suite and production deployment were not run.

The machine-readable receipt `release-gap-P09.json` contains exact case IDs, log hashes and tested file hashes. Logs are retained under `/Users/bruno/.local/state/dentro/p09-20261114`; earlier intermediate passing runs are retained separately. Existing task-owned CPU/PostgreSQL containers were reused, the prior private probe script was restored, and the disposable database was stopped afterward.

## Decision and limits

Strongest alternative: reuse the normal `open_repository` constructor for maintenance and then check the version. Rejected because it can update the database before detecting the mismatch that this phase must refuse. A separate existing-schema connection reuses the canonical schema identity and P08 engine instead of duplicating cancellation authority.

Status is a saved-progress view, not a fresh eligibility certificate. Successful totals are cumulative for the exact registered selection; `batch_examined` describes one turn. Failures are reported per invocation and are not a new persistent historical failure ledger. P09 does not establish nationwide source coverage, complete extraction, full database recovery or deployment approval.
