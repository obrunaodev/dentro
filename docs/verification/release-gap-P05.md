# P05 — Bounded exact-reference reassessment

Baseline `bb8b18a`; worktree initially clean. Started 2026-11-13 22:34:31 UTC, with a 45-minute deadline of 23:19:31 UTC. This continues the earlier P05 checkpoint without rewriting that historical receipt or other drafts. Scope is the legacy document-classification path and its queue integration; no live services or production history were changed.

## Query-plan finding and repair

The earlier query constrained digest equality but ordered only by observation ID and URL. PostgreSQL could satisfy that order through the observation-only index, then filter the digest. The earlier fixture plan discarded 1,000 unrelated references. A generic assertion that the plan contained “Index” was insufficient and has been strengthened to require digest in the index condition.

The repaired query expresses the entire `(digest, observation_id, document_url)` lower bound, constrains the upper digest and captured observation ceiling, and orders by that complete key. This is the exact digest's ordered key range. Initial minimum/maximum IDs are obtained through ordered indexed lookups, not a history-wide payload scan. Each fetch returns at most 100 reference rows. The first page captures its bounds under a repeatable read snapshot.

A candidate covering index was tested, then removed: the rewritten query uses the existing `source_document_references_pkey`. No new index, schema version or startup migration remains in the final change. The existing-index fixture plan used a bitmap index scan whose index condition contained the digest/key range; it fetched 221 matching references for its top-100 result and did not load observation payloads during pagination. One measured execution was 0.311 ms. This is a small isolated fixture measurement, not live throughput or a claim that the executor visits only 100 index entries under every planner choice.

## Processing and checkpoint contract

`reassess_archive` no longer loads whole runs or searches payload text with `LIKE`. It visits exact references, resolves one original observation at a time and refreshes only the matching hash/URL document. Reclassification-generated observations and historical-research sources are excluded. Existing official-source checks, canonical validation reads and P02 publication commit fences remain in place. A different archive cannot borrow a valid job's lease.

The latest-URL ledger is read without being overwritten. When resolving source versions, the lookup distinguishes publication URLs: sharing a PDF does not merge separate publication contexts. Dates are compared as timestamps, including timezone offsets, instead of lexical text order. These are generic identity rules, with no location, institution, organizer or concurso-specific exception.

The job's `payload.reassessment` stores its evidence revision, fixed observation ceiling and observation/URL cursor. Its initial ceiling is saved under the current job lease before publication-capable work. A crash before the page checkpoint replays that bounded page through existing idempotent `record_source_run` writes. After a page, cursor persistence and queue deferral commit in the same lease-fenced update; attempts are not spent on successful continuations. The job becomes due later, allowing other documents to run. The worker recognizes the returned `Acknowledged` result and does not finish the already-requeued job a second time. Deferred results also avoid a completed-job snapshot handoff.

`publish_document_facts` marks an evidence revision complete only when its traversal is exhausted and history indexing is ready. A newer requested revision resets traversal; an exhausted older revision may be recorded as completed while the newer request remains pending and is requeued. Successful earlier page writes do not falsely complete an unfinished revision.

## Missing historical references

Each classification turn advances at most one P04 metadata batch. Known references can still be processed while history is indexing, but absence or exhaustion is not treated as complete classification until indexing is ready. `reference_history_complete` causes a fresh traversal when backfill finishes: otherwise newly indexed references below a saved cursor, or above an earlier partial ceiling, could be omitted.

Incomplete/unresolved history leaves `worker_jobs.last_error` as `reference_history_pending_or_unresolved`, with the job queued and the requested fact revision incomplete. P04's `ingestion_migrations` and `ingestion_migration_items` retain the detailed accounting and per-observation reasons. These are backend/database statuses, not a new browser interface.

A completed unresolved indexing pass is not rewritten. The job saves a retry generation and starts a fresh bounded pass on a later turn, so repaired metadata is picked up automatically. Persistent unresolved data backs off, capped at one hour; no tight retry loop or reset of unrelated dead jobs is introduced. Engineering must repair genuinely malformed historical metadata before that history can be considered fully indexed. Known valid evidence remains subject to the existing publication guards throughout.

## Regression coverage

The tests use real SQLite and PostgreSQL stores and real queue leases. The traversal fixture contains 1,000 unrelated observations and 221 matching references; pages are 100/100/21. Additional cases cover:

- Multiple document URLs in one observation, nonpositive imported IDs and references arriving above a captured ceiling.
- A real requested-revision change during a multi-turn traversal, fresh claims between turns, and incomplete revisions staying pending.
- Bounded backfill, repaired malformed history resuming automatically, and a fresh traversal including late references after indexing completes.
- Crash after actual persistence, followed by retry without duplicate reclassification runs.
- Another queued document obtaining work before the deferred document, with unrelated exhausted work preserved.
- Expired workers being unable to replace saved continuation state, and a mismatched archive being rejected before maintenance writes.
- Latest-source chronology across timezone offsets without merging independent publication contexts sharing a PDF.
- The actual worker returning `deferred`, leaving its job queued with no lease and no extra attempt, rather than acknowledging it twice.

The combined suite also reruns P04, P03, canonical readers, progress/API behavior, progressive publication and legacy publication races. Its final output and frozen-source hashes are recorded below and in the companion receipt.

The separate affected extraction suite has six pre-existing failures: four extraction-status assertions and two absent Docling model-runtime errors. Unchanged `bb8b18a` and the current implementation each ran 34 cases with the same four failures and two errors. The case identities are retained in the comparison receipt. These failures are not declared fixed or hidden by fixture changes. An intermediate current run filled the disposable database after accumulated suites; it was discarded as comparison evidence and rerun on a fresh disposable database.

## Alternatives and limits

The strongest storage alternative was an additional covering index. It was rejected after measuring the corrected range query against the existing primary key; the extra index and proposed migration were removed. Adding only `LIMIT 100` to the old loop was rejected because it would still mark a revision complete after a partial page. An in-memory cursor or seen-set was rejected because it would lose progress or grow with corpus size.

Only the existing task-owned local CPU client and disposable PostgreSQL container were used, without GPU access, an external network route or new packages/images. Existing application services, iaia, live data, previous drafts and older verification receipts were untouched. Raw evidence is under `/Users/bruno/.local/state/dentro/p05-20261113`; earlier exploratory logs are also retained in the task-private P04 directory. No production deployment, historical recrawl, live cohort qualification or broader release approval is included.

## Final verification and phase status

```text
Ran 184 tests in 342.455s

OK
```

Zero failures, errors or skips in the complete integration selection. Final source hashes match the unchanged files used throughout this run. The separate extraction selection ran 34 cases on both unchanged baseline and current code, each with four failures and two errors and identical failing case identities. Those failures remain unresolved; they are not presented as passing checks.

`git diff --check` and Python syntax checks pass. The task client exited 0 and its disposable PostgreSQL database stopped cleanly. P05 is implemented, integrated and tested locally within 45 minutes, without deployment or live history processing. This closes the P05 implementation checkpoint; broader release approval and inherited extraction-runtime gaps remain open. P06 was not started.
