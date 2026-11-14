# P06 follow-up review — merge fencing and permission lock order

Reviewed baseline `00a44b0` in the initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-14 00:11:44 UTC; 45-minute deadline 00:56:44 UTC. The review found two reproducible P06 defects, so this turn repairs P06 rather than starting P07. Original phase reports and other drafts remain unchanged.

## 1. A merging identity could receive positive destination proof

Admission's `_request_identity_merge` persists `contest_workspaces.processing_state='merging'` while the identity merge awaits its worker. This is a real intermediate state, not a test-only value. `ingestion_work.lock_association` refuses execution while it is present. The destination resolver previously checked the confirmed institution/notice and permissions but ignored this state. Consequently both the preview and the authenticated P06 inspection could report a usable replacement that the actual worker would refuse to run.

`ingestion_migration_destination._association_destination` now rejects a merging workspace using the same condition as the worker. The rule applies to every workspace, source and concurso. It covers pending and already-applied associations: merging changes identity ownership, so neither is fresh positive retirement evidence during that transition. It also applies when requesting a paused-route preview.

The SQLite and PostgreSQL regression first reproduced four failed subtests: queued and applied destinations on both databases. It now checks rejection in both preview modes, a non-authorizing `replacement_required` receipt, unchanged queue rows, and restoration of the original stable receipt when the merge state is removed without changing input. A second regression preserves a valid preview, starts merging, then invokes the actual final proof transaction; it must recheck current state and withhold positive proof. It does not merely test the initial reader.

## 2. Assessment could block the writer whose record lock it needed

The earlier preview explicitly locked the canonical workspace before checking official-record permissions. The final P06 proof transaction also locked workspace/resource/association before invoking that permission check. Normal processing can hold the official record before it needs the workspace. This creates a lock cycle: the assessor waits for the writer's record while the writer waits for the assessor's workspace.

A two-connection PostgreSQL regression confirmed this order problem. One connection held the official discovery-record row, the assessment waited on it while retaining the workspace, and the record owner attempted its workspace write. The unfixed code produced:

```text
psycopg.errors.LockNotAvailable: canceling statement due to lock timeout
CONTEXT:  while updating tuple (0,2) in relation "contest_workspaces"
```

The fixture uses bounded lock waits, not an indefinitely blocked process. Its observer verifies that assessment actually reached a database lock wait before testing whether the writer can finish.

The preview now validates destination permissions before its explicit canonical-workspace locks. Record links and grants are visited in stable order, followed by canonical candidates in workspace-ID order. The final P06 transaction similarly invokes the existing current-destination/permission resolver before explicit workspace/resource locks, then repeats validation under the final resource/association/grant locks. This follows normal worker evidence validation order and preserves the second check against a change during acquisition. No permission check, route fence, immutable-input check or original-row comparison was removed.

The new concurrency case exercises both the complete assessment path and the final receipt transaction separately, with real repositories/connections and no mocked internal resolver. In each case the record owner can perform its workspace write, release its record, and let assessment finish with a valid proof; queue rows remain unchanged. The assessment has a five-second lock timeout and each future has a six-second result bound. This proves the demonstrated record/workspace interaction, not every possible graph of unrelated application locks.

This receipt supersedes the explicit permission/workspace ordering described in the original P06 report for current code. That historical report is retained. P08 must still prove its queue-table/lease-drain integration; this repair does not authorize cancellation or remove any maintenance lock.

## Scope and verification

Changed application files are only `ingestion_migration_destination.py` and `ingestion_retirement_selection.py`; regressions are in `test_retirement_selection.py`. No schema change, threshold change, source-specific rule, extraction/model invocation, dependency, route mutation or retirement operation was added.

The full verification selection includes authenticated selections, M01 capture, legacy preview/destination assessment, migration, exact document references and the restricted validation worker. Final counts, logs and source hashes are in the companion JSON receipt. The two private-PDF tests remain explicitly unavailable and skipped; they are not claimed as new original-PDF evidence.

```text
Ran 182 tests in 68.894s

OK (skipped=2)
```

There are 180 passing cases, zero failures/errors and two skipped private-input cases. All 35 P06 cases pass, including the five additional test cases from this repair. Changed source hashes remained identical through the final run. The three changed Python files parse, and `git diff --check` passes. The test client exited 0; its disposable database stopped cleanly.

The strongest alternative was a global assessment mutex or relying on P08 alone to reject misleading proof. A global mutex would add unnecessary serialization, and a later rejection would leave P06's positive evidence misleading. Matching the existing worker merge boundary and evidence-first order repairs the demonstrated defects directly.

The review also inspected P07's existing recovery path. `repair_association_jobs` preserves association attempts but calls `_schedule`, whose `JobQueue.enqueue` can reset attempts and `max_attempts` when reviving a cancelled/succeeded queue row. P07 must test and preserve both budgets; association-counter preservation alone is insufficient evidence. This is a next-phase finding, not a fix claimed here. No staged activation obligation or paused-cutover bridge was implemented in this P06 repair.

Only the task-owned local CPU client and disposable PostgreSQL were used. The three previously running unrelated test databases, all application services, iaia/GPU consumers and live data were left unchanged. Private evidence is under `/Users/bruno/.local/state/dentro/p06-review-20261114`. No previous draft was edited. This is local implementation/test evidence, not deployment or release approval.
