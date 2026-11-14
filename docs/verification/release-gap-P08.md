# P08 — Proof-gated atomic retirement

**Implemented and verified locally; not deployed.** This receipt supersedes the incomplete P08 checkpoint without rewriting its evidence. P09, real retirement, route cutover and broader release approval remain outside this phase.

Baseline `09a50f9`, implementation worktree `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. The resumed run started 14 November 2026 at 08:43:46 BRT; verification completed at 09:06:09 BRT, within its 45-minute budget. The saved checkpoint hashes matched before work resumed. Only existing task-owned local CPU/PostgreSQL containers were used; the client exited and its temporary database was stopped. No live service, GPU consumer, other draft, dependency or image was changed.

## Admission and compatibility

`retire_jobs(repo, migration_id, reason, batch_size=100, registration_id=..., continuity_ids={candidate_id: obligation_id})` is an owner-maintenance library API. It is not a browser control or public HTTP endpoint. P09 remains responsible for verified-selection CLI inputs; the existing reason-only command now refuses cancellation precisely because the authenticated inputs are missing.

A reason string cannot authorize work removal. The function verifies the owner-registered M01 artifact, digest, snapshot header and exact selected IDs before taking cutover locks. It binds each selected candidate and representative to their frozen row fingerprints. The registration is rechecked under a share lock before mutation. Supplied IDs must resolve to actual P07 obligations matching the same manifest, candidate and original identities.

The initial supported kinds remain `contest_attach` and `document_link_attach`, inherited from P06. Unsupported selected kinds remain deferred. Unselected/new queue rows are never absorbed. The broad legacy-kind filter is retained for preview and the lease-drain guard, not as cancellation authority.

New additive schema **60** contains:

- `ingestion_retirement_bindings`: versioned migration-to-registration identity.
- `ingestion_retirement_members`: frozen membership, candidate/representative fingerprints, outcomes and committed proof receipts, indexed for bounded progress and representative protection.

Runtime roles can read these records but cannot insert or alter them. Initialization and normal permission provisioning also prevent runtime writes to retirement plans and journals. Generic migration cursor/count JSON cannot authorize cancellation; returned counts are recomputed from protected member outcomes.

Existing `ingestion_retired_jobs.previous_row` keeps its original format and exact original job values. Historical journals remain readable. Old broad plans cannot silently resume under the new semantics and require a new verified migration ID. No old rows, manifests or user profiles are rewritten or backfilled at startup. SQLite remains an explicit legacy-file compatibility target and the existing M01 artifact format; application runtime continues to require PostgreSQL.

## Transaction and lock order

Artifact copying, hashing and parsing happen outside database locks. A bounded apply transaction then:

1. Locks actual route owners in sorted order and obtains a nonblocking retirement-maintenance advisory lock.
2. Requires both shared-resource and catalog owners paused, locks the registration and binds the exact plan membership.
3. Reuses canonical permission, source, identity, immutable-input, origin and destination validation. It locks workspace/resource/provenance and original queue rows before taking the queue maintenance lock. The continuity row is reread after its final share lock, so a concurrent blocked-state change cannot be missed.
4. Acquires the existing `SHARE ROW EXCLUSIVE` queue table lock using **NOWAIT** and rechecks unexpired legacy leases.
5. Writes the exact original job journal, validated selection/obligation/input identities, manifest digest, paused epochs and proof hash; cancels the selected row; updates protected outcomes and the migration cursor/counts; commits together.

The maintenance lock serializes competing retirement calls. NOWAIT avoids an upgrade cycle with a writer already holding queue-table access while waiting for evidence rows. Transient lock/deadlock/serialization/statement-timeout failures roll back before returning `IngestionContention`. PostgreSQL lock and statement waits are bounded. No network, model or extraction work occurs under these locks.

The strongest alternative was to take the queue table lock first. Rejected because that reverses the existing evidence-to-queue lock order. Tests retain the same table-lock strength while proving bounded contention and atomic rollback.

## Outcomes and recovery

Each member is stored as `pending` (not scanned), `deferred` (current proof is missing/stale/blocked) or `retired` (the cancellation and journal committed). Deferred reasons remain in `ingestion_retirement_members.receipt`; maintenance operators/engineering resolve the actual evidence or obligation issue and resubmit verified IDs. They must not edit a success flag or use a free-text exclusion.

`scan_complete` means no unscanned selected members remain. `complete` additionally requires no deferred members. `deferred_ids` remain addressable after the scan cursor passes them. A supplied current obligation can retry such an ID without re-retiring successful members or double-counting. These values describe the fixed selected plan, not nationwide completion.

Representatives reserved by bound plans cannot be retired through another batch, including another plan. Multiple candidates can share a representative safely. Existing v2 applications, queue IDs, generations, consumed attempts, retry maxima and backoff remain unchanged. P07 activation still requires the real next active epochs; no future epoch is fabricated in a runnable job. The upstream `retirement_authorized: false` inspection value is preserved and never used as authority; P08's committed member outcome plus journal records the actual retirement.

## Acceptance evidence

Private evidence: `/Users/bruno/.local/state/dentro/p08-completion-20261114`.

| Gate | Verified coverage |
| --- | --- |
| Missing/stale/revoked proof | Missing mapping, revoked grant, changed bytes, modified original and blocked obligation leave jobs unretired. |
| Destination changes during commit | Real PostgreSQL transactions establish a lock wait, change the destination or block the obligation, and verify no cancellation. Provenance removal cannot pass its held share lock. |
| Atomic failure | Real triggers fail at queue cancellation and at final cursor persistence after cancellation was written. Journal, cancellation, plan/member state and cursor roll back; retry commits once. |
| Concurrency | Concurrent apply calls coalesce or report bounded contention, with one journal and stable counts. An existing queue writer causes safe NOWAIT deferral. |
| Old data and permissions | Old journals remain readable; old broad plans refuse resumption. Real restricted credentials cannot invoke maintenance or forge outcomes. Full schema SQL is replayed twice with journal/member records and a private profile retained. |
| Scope and progress | Unsupported/post-snapshot jobs stay untouched; deferred IDs retry behind the cursor; shared and cross-plan representatives survive. |
| Destination continuity | Nondefault association/queue budgets, backoff and generations survive retirement and activation. Applied work does not get another extraction/application. |

Final results:

```text
P08 acceptance and migration: Ran 55 tests in 32.368s — OK
P07 continuity and manifests: Ran 47 tests in 57.046s — OK
P06 selection and runtime:    Ran 46 tests in 30.776s — OK
Publication races/Unicode:   Ran 36 tests in 86.715s — OK
```

**184 distinct tests passed, with zero failures, errors or skips.** PostgreSQL is used for normal integration cases; explicit legacy-file cases validate SQLite compatibility. Backend discovery loaded 4,424 cases with zero import failures; the entire suite was not executed. Changed application/test hashes match the executed files, Python syntax checks pass, and `git diff --check` passes.

The resumed initial run found two fixture errors: a paused legacy worker attempted normal completion. Its existing superseded-job acknowledgment is now used; production route guards were not weakened. That failed log is retained as `focused.log`. The final acceptance run includes the corrected fixture and forced schema replay.

P08's scoped implementation and acceptance are complete. No production-copy upgrade, official-source coverage certification, real queue retirement, deployment or P09 implementation is claimed.
