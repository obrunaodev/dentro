# P02 — close the legacy classification commit gap

Started 13 November 2026 at 19:18:05 UTC; deadline 20:03:05 UTC. Base `da6c55b`. Scope: the legacy classification publication boundary demonstrated by P01, including its prepared catalog consumers. Status: **implemented and verified in isolation; not deployed**. Final execution results and hashes are recorded in the companion JSON receipt. This task does not deploy anything or certify the remaining release gates.

## Repair

`legacy_publication_validation.py` checks the immutable identity of each enrolled document against the canonical resolver: document hash, required policy, candidate ID, decision ID, selection generation and extracted text. An imported `accepted` Boolean is insufficient. Missing, relabelled or inconsistent identity cannot turn decision-bound text into never-enrolled legacy evidence. Existing genuine never-enrolled compatibility remains; v2 catalog records keep their existing separate ownership/publication contract.

The same transaction checks the official publisher and existing resource permissions, reusing `require_resource_permission`. A deleted grant cannot make previously owned bytes fall back to legacy permission. Permission lookup is bounded; it does not scan observation bodies. The classification read captures the registered publisher revision in `source_observations.payload._legacy_source_revision`; changing that authority revision before publication refuses the stale interpretation even if the source remains approved.

`put_reviewed_opportunity` performs these checks in its existing transaction, after verifying the worker lease and before any automatic opportunity, evidence link or version becomes current. The existing document read fence and permission row locks remain held through commit. Raw source-run persistence and assessment remain separate: stale observations may remain as retained history, but cannot authorize a current catalog result. No PDF parser, OCR or model inference is added to this transaction.

`public_records`, prepared catalog reads, catalog projection commit and snapshot publication also apply the guard. Thus rejecting all pages after a previous successful publication withholds its old facts/roles/dates from current catalog output, including a prepared record that has not yet been rebuilt. The original opportunity/version history is preserved. Current raw-row identity and prepared opportunity revision are checked so validating a newer opportunity cannot authorize an older copied payload.

Evidence locks are acquired before dirty/catalog publication rows, while the original dirty-row-before-worker-lease order is retained for projection commits. This avoids the queue inversion caught by the pre-existing PostgreSQL concurrency regression. Assessment remains outside the commit transaction. No acceptance threshold, source-specific exception, schema, queue protocol, v2 ownership algorithm or dependency changes were made. Legacy automatic records now require indexed current-evidence reads during publication; this adds database work and is not a production-throughput certification. Reviewed records and v2 records retain their existing history-free publication path.

There is no new browser flag or screen. This is backend/API publication enforcement: invalid records are omitted by current catalog readers until current authorized evidence is processed. Previously exported browser/CDN copies still require the existing V14 invalidation gate; this repair does not claim to revoke cached files already delivered to clients.

## Acceptance evidence

| P02 requirement | Executed behavior |
| --- | --- |
| P01 PostgreSQL races | Seven scenarios at both source-run persistence and materialization boundaries: unchanged input, rejection, replacement, policy rotation, publisher revocation, grant revocation and lease loss. Restricted application/validator roles and real validator commits/outbox are retained from P01. Invalid scenarios assert zero newly inserted opportunity rows, not merely a filtered read. |
| SQLite deterministic cases | Identity/Boolean/missing-hash refusal, unknown publisher, deleted grants, source-revision change, all-pages rejection, rollback/retry, pending request and prepared revision binding. |
| Crash before commit | Real database triggers fail after the opportunity write but before its version insert. The transaction rolls back; no current opportunity survives. Retained reclassification source-run history resumes on retry. |
| Retry after successful commit | Repeating the same reclassification produces one public opportunity and one committed version. |
| All pages rejected after success | Original/version history stays retained; public records, prepared records and consultation text are withheld. After restoring valid v2 read ownership solely in the isolated fixture, the actual current-fact reader also returns no contributing facts. |
| New request during processing | Actual `publish_document_facts` completes only the captured old revision; a later requested revision remains outstanding. The fixture seeds a real original collection run rather than reclassification-only history. |
| Prepared result changes during projection | Decision changes between preparation and the projection commit cause a null prepared payload, using the real I/O transaction boundary. |
| Snapshot after revocation | A previously prepared record remains stored for history but is omitted by actual snapshot export after its permission is revoked. |
| Unchanged allowed evidence | Baseline publishes once; independently accepted page 2 survives rejection of page 1; existing reader/partial-publication regressions run. No extraction/OCR/subprocess is permitted during the measured race. |

The longer concurrency fixture methods deliberately keep the approved read, second-connection mutation and post-commit observations together so route/lease transitions cannot accidentally precede the tested write. Shared domain behavior still uses the actual admission, validator and repository functions. The generated two-page PDF and controlled candidate decisions test consistency, not model/OCR accuracy. There is no new original 69-page edition replay, browser run, production-copy recovery or nationwide coverage claim in P02.

## Reproducible test selection and runtime

The task reused its own existing disposable client and PostgreSQL container, not any pre-existing application database. Client image: `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`; PostgreSQL: `sha256:dc638cdfb3aa32b6ff16a84de36d866b2c9f1089da8b6f23b060f874d3e1e8ce`. Client: 2 CPUs/2 GiB/read-only source; DB: 1 CPU/1 GiB/768 MiB tmpfs/no exposed port. Their network namespace has no external route. No GPUs, packages or new images were requested.

The actual entry command was `docker start -a dentro-p01-20261113-probe`, whose test-only `/proof/probe.py` loads these suites through `unittest`:

```text
test_legacy_publication_commit
test_legacy_validation_readers
test_pdf_refresh
test_progressive_publication
test_validation_requirement_loss
test_ingestion_workspace_text
test_document_validation_status
```

The same invocation then runs `test_catalog_projection` and `test_catalog_projection_postgres` with `DENTRO_PROGRESSIVE_PUBLICATION=0`, their older compatibility mode. The P02/current reader group uses progressive publication enabled. `DENTRO_PDF_LAYOUT=0` selects existing native extraction for fixtures; explicit layout I/O regressions retain their own test configuration. Layout/model accuracy is unchanged and is not certified by this run. `PYTHONPATH=backend:backend/tests`, with `/work` also added for the existing tools tests. Test-only reserve is zero; the test database URL points only at the isolated loopback namespace.

Exploratory errors are disclosed rather than counted as passes. The initial 175-case run had fixture permission errors, absent local layout models and then temporary DB WAL exhaustion. Roles were corrected using the existing restricted-role provisioner; fixture mutations use a separate owner connection without weakening runtime permissions. The 22-case focused run exposed a fixture with no original collection input for reassessment. A 139-case intermediate run also lacked `/work` in the tools import path. These setup issues were corrected. Later 146/148-case groups passed before the final identity/revision checks were finished; they are not substituted for final source verification.

The existing catalog suite also caught an introduced lock-order deadlock, which was repaired by preserving the original dirty-row/lease ordering. Its classification compatibility assertion fails on unmodified `da6c55b` when forced into progressive mode; that baseline was reproduced from a separate archived source tree. Running that older suite in its intended non-progressive mode does not disable P02's progressive cases. The existing publisher history-access regression additionally caught a version query being applied to reviewed records; that unnecessary query was removed from their compatibility path. Final source and test hashes are compared after the full run.

Only the disposable DB's WAL limits were set to 64 MiB maximum/32 MiB minimum, and its ephemeral data was reset between completed fixture runs. No host PostgreSQL/Docker settings or retained production-copy data were changed. Private logs, baseline archive, execution scripts and hashes are under `/Users/bruno/.local/state/dentro/p02-20261113` (the reused client wrapper and baseline tree are in the task-private P01 directory).

## Review and retained scope

Strongest alternative: delete stale catalog/cache files or re-extract before each classification. Rejected because cleanup timing cannot protect an in-flight commit and unchanged accepted text should be reused. The implemented boundary checks authoritative identities under existing transaction fences and preserves historical evidence.

Only the two existing application modules, one new guard module, one new regression module, this report and its sanitized receipt belong to this change. Other drafts, original phase receipts and running application/GPU services are untouched. No next repair phase or deployment was started. The task-owned client exited 0 and the database stopped cleanly with exit 0; no task container remains running. Exact test totals and source hashes are in the final receipt.

## Final verified results

```text
Ran 150 tests in 146.499s

OK
Ran 16 tests in 2.138s

OK
```

Total: **166 tests passed, zero failures/errors/skips**. All four changed application/test file hashes match the source used by this final run. Earlier runs are historical exploratory evidence only. P02 is complete; P03 and production activation have not started.
