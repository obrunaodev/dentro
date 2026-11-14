# P07 — Destination continuity across a paused cutover

Baseline `a2acf48`, initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-14 00:38:13 UTC; 45-minute deadline 01:23:13 UTC. This implements destination continuity and preserves retry allowances; it does not implement P08 cancellation, deploy code, change actual route ownership or operate on production data. Previous drafts and phase receipts remain unchanged.

## Durable obligation and actual ownership

`stage_continuity(repo, selection_id)` is an owner-maintenance operation. It loads an immutable positive P06 inspection by its stored hash, authenticates the manifest/current frozen selection through P06, and requires both shared-resource and catalog owners to have actually moved from their inspected epochs to the next paused epochs. The source and shared-resource owners must already be v2; the inspected catalog owner can still be legacy or already v2. The source owner must remain unchanged.

It reuses canonical permission, identity, immutable-input and retained-provenance checks under the existing locks, compares the live legacy rows with their frozen fingerprints, and journals a content-addressed obligation. No extraction, download, model invocation, replacement materialization, queue cancellation or route update occurs while staging. Original pending work remains stored. Existing route fencing prevents the old queue payload from executing CPU/model work while paused; this phase adds no runnable old-epoch handoff.

The new additive schema allocation is **59**, verified free after P06's version 58. `ingestion_destination_continuity` stores the obligation ID, authenticated selection, source and association identity, immutable payload, state, result and timestamps. The payload binds the paused route snapshot, exact effective input/generation/fingerprint, raw revision, queue identity, and both association/queue allowances. It contains hashes and metadata, not another PDF or extracted document body. Reinitialization is additive and performs no historical scan.

The PostgreSQL maintenance owner alone can insert obligations or alter their identifying payload. The runtime role can read them and update only `state`, `result` and `updated_at`. Initialization and normal role provisioning both enforce these grants. An application-supplied success status cannot create a valid obligation or replace its owner-registered identity.

`activate_continuity(repo, obligation_id)` first verifies that identity, then requires the actual next v2 epochs for both paused domains, with the source still at its inspected epoch. It does not put a predicted epoch into a live lease. An intermediate activation, with only one domain back in v2, waits; a later second pause invalidates the old obligation. Missing/changed owners cannot silently adopt it.

Before binding, activation rechecks exact origin/provenance, business identity/aliases, official permission and the exact grant, immutable bytes and resource raw/semantic revisions, generation/fingerprint and the stored queue identity/allowance. It validates permission evidence before explicit workspace/resource locks, preserving the P06 lock-order repair. It then locks current workspace/resource/association, origin and queue rows, rechecks evidence, and commits the current desired fence, existing queue handoff and outcome together.

Concurrent activation coalesces on the existing association and queue row. A changed fence alone can be reread safely after waiting, provided the immutable effective input is identical and the actual owners match. Generations are not advanced. Applied work keeps its stored result/application and succeeded queue row; it is not extracted again.

## Budgets and ordinary recovery

`ingestion_work.recover_handoff` updates the existing row directly instead of using `JobQueue.enqueue`'s cancelled/succeeded-row reset. It preserves queue ID, `attempts`, `max_attempts`, priority and `available_at` backoff. Association attempts, maximum, fingerprint and applied/desired generations are also retained. A wrong queue association, dead job, exhausted allowance or live lease cannot be rebound as fresh work. New-semantic-input scheduling is unchanged.

Retry counts already consumed by earlier queue claims remain consumed; ownership repair does not refund them or reset them. An old-epoch claim is rejected by the existing execution fence before work starts. Activation waits for its live lease to finish; the existing worker can acknowledge it as superseded, after which the same row is rebound with its remaining allowance.

Ordinary selected-source recovery now uses this preserving handoff as well. It cannot bypass an unfinished obligation to rebind a stale-fence association. This check applies only to the same desired generation/fingerprint. If a different, independently authorized origin already established a current executable association, a failed origin must not suppress that valid association's recovery. A regression first reproduced the latter being stuck on both databases, then verified recovery after the check was narrowed to stale ownership. Each origin keeps its own proof and provenance; the failed origin is not marked valid.

The preexisting missing-job recovery path remains unchanged: it can create a missing handoff subject to the association's existing allowance. P07's authenticated continuity path requires its original queue row and will not reconstruct or invent a lost queue budget.

## Runtime and statuses

The existing dispatcher calls `dispatch_continuity` for selected active v2 sources before ordinary association recovery. A turn examines at most its validated limit (default 100, maximum 1,000); it is not a drain-until-empty loop. No extra service, model or scheduler was added. The dispatcher leaves obligations alone while either global domain is paused.

| Stored state | Meaning and handling |
| --- | --- |
| `staged` | An owner registered the obligation. API result `waiting` means activation is incomplete or the existing handoff still has a live lease. The bounded dispatcher retries when the source/owners are active. |
| `bound` | One activation committed current fences and a current destination atomically. This records successful binding; it is not permanent permission or retirement authority. A direct repeat validates again. |
| `blocked` | Evidence, identity, bytes, ownership sequence or allowance no longer matches. The result stores the concrete reason. It is excluded from automatic activation; engineering/operator requalification is required. No old queue row is deleted or revived. |

These are backend maintenance functions, dispatcher behavior and database receipts. P07 adds no browser interface, public HTTP endpoint or operator CLI. P09 remains responsible for operator commands/status. Operational database failures propagate and roll back rather than being labelled successful or silently resetting budgets. Failed metadata updates use the originally read state/result as a compare-and-set, so a losing attempt does not overwrite a concurrently committed outcome.

## Contract required by P08

`validate_staged_continuity(db, obligation_id)` rechecks the owner-registered body inside the caller's paused cutover transaction. It requires an actual transaction, the exact paused owners, current source/grant/origin/identity/bytes, frozen legacy rows, recoverable destination and remaining allowances. It holds the proof's relevant locks and a share lock on the obligation before returning. Cancelled/succeeded *v2* handoffs can represent recoverable paused work; dead/exhausted work cannot. All P07 return values remain `retirement_authorized: false`.

A **record alone is insufficient for retirement**. P08 may adopt an obligation only after this transactional recheck, its own queue maintenance lock and lease-drain/original-row protections, and an atomic journal/cancellation/cursor commit containing the obligation ID. The journal plus the durable obligation and bounded activation consumer then identify recoverable replacement work even if a process crashes before reactivation. P08 must separately prove lock composition with the existing queue-table lock; P07 does not assert that prepending it to row locks is automatically safe.

For applied work, the exact durable application is retained. For pending work, the paused obligation and same bounded queue row are retained until actual activation. Revocation or changed evidence must defer the relevant retirement or block activation, rather than borrow another origin's authorization or revive a dead destination. A runtime `bound` flag is not a substitute for this current proof.

The existing `retire_jobs` implementation is unchanged and does not yet consume these records. No real retirement was executed. Tests of the old command still operate on synthetic stores; they do not establish P08 enforcement or production approval.

## Acceptance evidence

New SQLite/PostgreSQL cases cover:

- Real active → paused → active transitions, idempotent staging, dispatch and binding, preservation of both nondefault retry budgets/backoff, original queue IDs and generations.
- Applied results/applications retained without another extraction execution; paused old leases rejected before processing and not stolen during activation.
- Partial activation waits; a second pause rejects the old obligation.
- An actual legacy catalog owner can pause alongside active v2 processing and then adopt the new v2 owner; no assumption that catalog migration already happened is needed.
- Revoked grant/source, changed raw or semantic revision, changed institution, merging/redirected workspace, missing origin, exhausted association and dead queue work prevent stale binding; generic recovery cannot bypass stale cutover ownership.
- Trigger-induced staging failure retains all old work and no partial obligation; activation failure rolls back desired fence, handoff and outcome together; bounded retry succeeds after the fault is removed.
- Two independently evidenced origins coalesce onto one association/queue row; revoking one grant does not erase or strand the other origin or its subsequent recovery.
- Paused transactional validation rechecks current evidence and budgets, including an already-superseded recoverable v2 handoff.
- Additive SQLite/PostgreSQL schema replay twice retains staged evidence, old rows and queue state.
- Two concurrent PostgreSQL activation calls coalesce without generation/allowance reset. Restricted runtime credentials can activate but cannot insert/forge the immutable obligation or its source identity.

Exact final outputs, source/log hashes and inherited regression results are in the companion JSON receipt. Private evidence is under `/Users/bruno/.local/state/dentro/p07-20261114`. Intermediate failures are retained as development evidence, not counted as passing checks.

```text
Ran 155 tests in 81.118s

OK
```

All 28 new P07 cases pass on SQLite/PostgreSQL, as do the other 127 core migration/selection cases. The complete final core run has zero failures, errors or skips. The final application/test hashes match the files used in that run; all nine changed Python files parse, and `git diff --check` passes. The test client exited 0 and the task's disposable database stopped cleanly. P07's scoped acceptance is implemented and tested locally; the broader release is not approved by this receipt.

The broader inherited selection ran 207 cases in 347.954 seconds: 173 passed, 17 were skipped and 17 scheduler cases errored during setup with `RegistryNotInitialized: Reference registry has not been imported`. An isolated archive of unchanged baseline `a2acf48` reproduced the same 17 scheduler case identities and setup exception in 1.636 seconds. Their setup does not seed the reference registry. They are outside this repair and were not edited or called passing tests. Other unavailable original-PDF/CPU integration fixtures are explicitly skipped in that inherited run. The inherited result is **not an all-green suite or full production-workflow approval**.

That inherited run preceded only the final narrow legacy-catalog compatibility branch and accurate re-staging status return, with their explicit regressions; the final complete core selection was rerun after both. Re-staging an existing blocked obligation returns its stored blocked status, without silently reviving it. Separate source identities are retained for the runs. No other application change was made between them.

Strongest alternative: rely only on ordinary recovery after fixing its retry reset. That cannot bind cancellation to a frozen origin, input and ownership transition. The owner-authenticated per-destination obligation reuses existing owners and permission/reconciliation primitives, with no new global ownership protocol or always-running service. Calling the active materializer while paused or manufacturing a live future epoch was rejected.

Only the task-owned local CPU test client and disposable PostgreSQL were used. All real services, other local test databases, iaia/GPU consumers and live data were preserved. No dependency/image was added, no SSH or live API call was needed, and no earlier draft was rewritten. This is local implementation and verification, not deployment or completion of P08/the full release.
