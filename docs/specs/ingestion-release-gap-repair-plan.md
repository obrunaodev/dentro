# Ingestion release gap repair plan

Prepared 13 November 2026 against `57b6ba3` in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
Status: **proposed work; no implementation or deployment is authorized by this document alone**.
Execute one named card per request. All limits include investigation, implementation, tests and handoff.
This is a separate plan; do not edit the earlier specifications or receipts to make their completion claims match new results.

## 1. Objective and boundaries

Finish the migration boundaries needed to release one validated source cohort without losing necessary pending work, publishing stale evidence, or scanning an unrestricted history for one document.

Keep PostgreSQL, its job queue, the monorepo, existing containers, current validator and CPU-first extraction. No new queue, model, framework, extraction engine or generalized rewrite. Qwen remains last resort; these repairs should not require inference or GPU access.

The following are distinct:

| Finding | Evidence and confidence | Required action |
| --- | --- | --- |
| Retirement does not require destination proof | Confirmed: `ingestion_retirement.retire_jobs` selects by kind/protocol/state/cursor, journals and cancels; it does not consume M01/M02 proofs | Implement proof-gated retirement; preserve old journals |
| One-document reassessment reads unbounded observations | Confirmed: `extraction_jobs.reassess_archive` uses run-level lookup and `fetchall`, then Python filtering; fallback uses payload `LIKE` | Exact references and bounded resumable traversal |
| Approval could change between classification read and commit | Unproven externally visible failure: `record_source_run` assesses before persistence; read and request checks do not alone prove commit correctness | Reproduce with real concurrency first; repair only an observed gap or demonstrate the existing fence |
| Validation completion is being confused with full ingestion rollout | Confirmed difference between page-validation and broader rollout acceptance | One release evidence matrix |
| V12 backup verification is not a new restore rehearsal | V12 reports archive decoding/hash and scoped rollback, explicitly no fresh server restore in that run | Find reusable compatible restore evidence or perform bounded isolated recovery rehearsal |

R13-01 passed 118 tests on its frozen source and is not deployed. V13 approval has not been rerun. Do not call that repair incomplete merely because these different boundaries remain to be checked. Do not claim a leak, lost production work, or measured performance bottleneck from static inspection alone.

## 2. Operating contract for every card

1. Read this card, applicable `AGENTS.md`, its immediate predecessor receipt, and only the listed relevant code. Do not reread the entire chat, every specification or all historical receipts.
2. Record start time, deadline, HEAD and initial `git status --short`. Use the clean worktree above or a clean derivative. `/Users/bruno/projects/dentro` has unrelated drafts: do not modify, stage, reset or clean them.
3. Inspect actual signatures and migrations before edits. Names suggested below for new records/tests are design descriptions, not existing APIs. Reuse equivalent existing records instead of duplicating state.
4. Default to one agent. Keep related cards with the same agent/context. Subagents require explicit authorization; no delegation just to repeat source reading. If authorized, use Terra 6.1 Light for bounded work and merge sequentially.
5. Use existing prepared dependencies and isolated SQLite/PostgreSQL fixtures. A PostgreSQL-dependent gate with skips is incomplete. No new packages without approval. Never point tests at a live database.
6. Do not start, stop, deploy, reconfigure or restart existing services. Do not access GPUs, change runtime settings or share a live queue. An isolated test container must have a unique name, no public port and bounded CPU/memory; preserve any pre-existing test copy. If no safe runtime exists, produce the precise blocker, not a live-service workaround.
7. Budget: approximately 5 minutes context, 25 minutes implementation, 10 minutes focused verification, 5 minutes handoff. Start no expensive new task after minute 35. At 10 minutes of any subprocess, inspect progress, logs and resources; if stalled, diagnose once and stop safely. No repeated identical retries, no unattended loops. At minute 45 checkpoint incomplete work and stop.
8. Tests must target observable behavior using real domain code; mocks only at network, process, clock or external service boundaries. Use deterministic barriers for races, not timing sleeps. Never weaken a test to match a bug or disable policy/lease/permission enforcement in production code.
9. One focused Conventional Commit per completed logical change, with tests. Stage explicit paths only. Do not amend unrelated commits. Check `git diff --check`. A failing implementation is not a completed phase.
10. Save a small additive receipt at `docs/verification/release-gap-<card-id>.md` (new files). Include exact test command/output, environment, elapsed time, commit/source identity, requirement IDs, limitations and the exact next command/card. Do not copy PDF bodies, credentials or large logs into Git.

If a card exceeds its scope, stop with: smallest failing case; actual versus expected; files/functions involved; attempted remedy; preserved state; one bounded continuation. Do not spawn an architectural redesign. Completion is evidence, not elapsed time.

## 3. Requirements and dependency order

| ID | Release invariant |
| --- | --- |
| G01 | Necessary work cannot be retired without an independently valid replacement or a typed, evidenced exclusion |
| G02 | Changed validation, ownership or source evidence cannot make stale classification current |
| G03 | One reassessment turn reads a bounded number of exact references and can resume without omissions |
| G04 | Paused/active route transitions cannot create orphaned replacement jobs or reset failure budgets |
| G05 | A recoverable database/archive baseline and compatible rollback are actually demonstrated |
| G06 | One pinned release carries evidence for the complete selected-source workflow and its negative cases |
| G07 | Unknown coverage and unresolved migration work remain explicit; no completion inferred from queue emptiness |

Execute sequentially by default:

`P00 → P01 → P02 → P03 → P04 → P05 → P06 → P07 → P08 → P09 → P10 → P11 → P12 → P13 → P14`

Independent branches, only if later explicitly authorized: P03–P05 after P00; P06–P09 after P00; P11–P12 after P00. P10 requires P02, P05 and P09. P13 requires P10 and P12. P14 requires P13. Shared schema allocation and integration remain serialized. These are maximum task budgets, not a promise that all cards need 45 minutes or that total completion takes one session.

## P00 — Reconcile the release contract

**Limit: 30 minutes. Dependencies: none. Output: evidence matrix, no application edits.**

Read `docs/specs/page-validation-architecture.md` V12–V14; `docs/specs/concurso-ingestion-v2-rollout.md` sections 4–6; `docs/verification/v13-release-review-20261113.md`; `r13-01-legacy-readers-20261113.md`; `v12-schema36-upgrade-20261113.md`; and the final continuation of `ingestion-v2-completion-m02.md`.

Create `docs/verification/release-gap-matrix.md` with one row per G01–G07 and applicable inherited rollout gate: enforcement point, test/receipt, source identity, environment, status, owner card and scope (first cohort versus expansion). Distinguish historical evidence, reproduced current evidence, implementation-only and deployed status. Record source cohort identity as unresolved until evidenced; do not invent a live source ID.

Inspect `ingestion_retirement.py`, `ingestion_migration_materialize.py`, `ingestion_migrate.py`, route ownership and existing schema allocation. Record the actual supported migration kinds. M01 duplicate assessment covers `contest_attach`/`document_link_attach`; do not silently treat that as coverage for all kinds cancelled by the older command.

Acceptance:
- V12 selection/catalog rollback is not labelled full database recovery.
- Current V13 status remains blocked/pending review, not automatically approved by R13-01.
- Exactly one bounded owner card exists for each gap; old evidence is retained, not rewritten.
- Define which legacy kinds may remain safely paused outside the first cohort, and which missing mappings block it. If global shared ownership makes isolation impossible, record that as a gate requiring proof, not an assumption.

Stop if the baseline is dirty or differs materially from the reviewed code; record changed files and adjust only this new matrix.

## P01 — Prove the read-to-commit behavior

**Limit: 45 minutes. Dependencies: P00. Output: deterministic regression or evidence that existing controls suffice.**

Read `document_facts.py` (`request_document_facts`, `publish_document_facts`), `extraction_jobs.py` (`reassess_archive`), `repository.py` (`record_source_run`, `_persist_source_run`, `_materialize_source_run`), `page_validation_readers.py`, and existing publication/invalidation tests located by content search.

Use a real admitted fixture and two PostgreSQL connections. Pause at an I/O transaction boundary after the selected page has been read but before source-run persistence/materialization. On the other connection reject its selection; then resume. Repeat with policy rotation and source/grant revocation. Inspect authoritative facts, current catalog projection and consultation reader, not only raw observation history. Retained stale historical evidence is permitted; current exposure is not.

Acceptance:
- Approved unchanged input still publishes once.
- Rejected/replaced input cannot become current after the barrier, or existing invalidation demonstrably withholds it until recomputation.
- Independently accepted neighboring evidence stays usable.
- A worker losing its lease cannot acknowledge success or write current results.
- No extraction, OCR or Qwen runs in this test.

If a failure exists, commit only a clearly identified diagnostic/reproduction outside the normal passing test suite, or retain it as a private patch with exact reproduction instructions. Do not leave a new failing default test suite claimed as complete. P02 converts it into a passing regression. If all paths already pass, P02 is verification-only; do not add redundant locking.

## P02 — Close only the demonstrated commit gap

**Limit: 45 minutes. Dependencies: P01. Scope: affected legacy classification boundary.**

Carry the existing policy ID, document hash, candidate/decision IDs and selection generations from the approved read to the relevant write. Revalidate them and current permission/lease under the existing transaction and document fence immediately before a result can become current. Reuse the canonical resolver; do not trust incoming `accepted` JSON.

Do expensive assessment outside locks. Find the earliest publication-capable write from P01; guarding only request creation or marking a request complete afterward is insufficient. If persistence and materialization are separate transactions, retain input identity and recheck at the second boundary or use an existing invalidation fence proven by P01. Do not simply enclose network/CPU work in one transaction.

Acceptance:
- All P01 races pass on PostgreSQL; SQLite covers deterministic data cases.
- Crash before commit leaves no partial current result; crash after commit/retry coalesces.
- Reject all pages after a prior successful revision: old derived facts/catalog/chat are withheld; an empty replacement must not silently preserve old acceptance.
- A newer request arriving during processing remains pending after the old request completes.
- Reader regression suite remains passing; no new extraction on reads.

Stop if the repair requires changing v2 ownership algorithms or acceptance thresholds. Report the narrow uncovered publication boundary instead.

## P03 — Add exact reassessment references

**Limit: 45 minutes. Dependencies: P00. Scope: reference storage and ingestion write path only.**

Read `extraction_jobs.reassess_archive`, `repository._new_observations`, source-document ledger writers, existing JSON/observation schema and migration allocation. First determine whether an indexed exact `(digest, observation ID)` relation already exists and is complete. Use it if available.

Otherwise add the smallest additive relation binding document hash to observation ID and document URL/source identity needed to distinguish multiple URLs or documents. Insert it in the same transaction as new observations; repeated identical observation ingestion must retain/reuse correct references. Do not replace `source_document_versions`, which serves latest-URL/version semantics. Do not embed another full document payload.

Acceptance:
- One observation with two PDFs yields two correct references; identical bytes from two independent sources preserve both origins.
- Same URL later serving different bytes does not erase historical reference identity or authorize stale current data.
- Duplicate insertion coalesces; foreign references cannot join the wrong source/document.
- Additive migration twice preserves old rows and user references on SQLite/PostgreSQL.
- No synchronous whole-history backfill at schema/application startup.

Reserve the next actual free schema version at implementation time, never hardcode a version from this plan. Do not alter historical migrations.

## P04 — Backfill references in bounded turns

**Limit: 45 minutes. Dependencies: P03. Scope: isolated maintenance/backfill and tests.**

Add a resumable observation-ID cursor with a captured upper bound. One turn reads at most 100 observation rows (existing limits may justify a smaller cap), parses outside long locks where practical, and atomically persists references plus cursor for that batch. Existing malformed payloads must get a durable failure identity/reason; they must not stall every later row or disappear from completion accounting.

Acceptance:
- More than two batches, boundary IDs, duplicates and restart after a committed batch produce no omissions/duplicates.
- Failure before commit advances neither references nor cursor.
- New observations beyond the captured upper bound use P03's normal write path; they do not extend the old batch forever.
- Oversized/malformed observations are reported separately and handled with existing payload/resource limits; no unbounded memory fallback.
- No archived PDF download/extraction occurs.
- Completion reports examined, referenced and unresolved records; unresolved is not “all migrated.”

No production backfill. A large production-copy run is not needed for the logic gate.

## P05 — Make reassessment resumable and bounded

**Limit: 45 minutes. Dependencies: P02, P04. Scope: reassessment query and queue progress.**

Replace run-level `fetchall` and payload-substring lookup in `reassess_archive` with exact references and keyset pagination. Use a stable cursor and captured evidence/request revision. Bound each job turn (initial target 100 references); retain desired/completed revision coalescing in `document_facts.py`. Yield to other work through the existing queue mechanism, not a tight while-loop.

If historical indexing is incomplete, request bounded backfill/defer with a reason. Do not conclude “no evidence” and mark classification complete. Determine latest applicable source/URL evidence through the indexed identity; historical rows must not overwrite a newer publisher observation.

Acceptance:
- Fixture with at least 1,000 unrelated observations and >200 relevant references completes over multiple turns; each fetched batch respects its bound.
- Multiple observations in one run do not make an unrelated document enter classification.
- Restart, repeated turns and a newer revision arriving mid-traversal preserve coverage and newest desired state.
- Missing reference backlog remains visible; after backfill it resumes automatically without resetting exhausted unrelated work.
- Two documents progress fairly; one large reference set cannot monopolize the worker.
- PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` on a representative fixture shows an indexed exact lookup, not full payload scanning. Record timing without claiming live throughput.

Run affected extraction/fact regressions; no broad historical recrawl.

## P06 — Define authenticated retirement selection

**Limit: 45 minutes. Dependencies: P00. Scope: proof data and validation, no cancellation.**

Read `ingestion_queue_manifest.py`, `ingestion_migration_assessment.py`, `ingestion_migration_destination.py`, `ingestion_migration_materialize.py`, `ingestion_retirement.py`, `ingestion_routes.py`, and existing migration tests.

Define a versioned selection tied to a complete frozen M01 manifest: snapshot identity, candidate ID, original row fingerprint, representative ID where relevant, exact origin/resource, destination association/provenance/input identity, captured route epochs, proof revision, typed disposition and reason. Reuse existing fields/tables where equivalent. Caller-supplied assessment dictionaries and `retirement_authorized` booleans are not authority. Authenticate manifest contents against a durable registered digest/identity; parsing a valid SQLite file is not enough to establish provenance.

Allowed initial outcome: `replacement_required`/`replacement_proven`/`deferred`, using project naming conventions. Do not introduce automatic exclusions from a free-text reason. Unsupported job kinds stay deferred. If a typed exclusion is essential for the first cohort, give it a separate evidence rule and tests; otherwise leave it out.

Acceptance:
- Incomplete/wrong/tampered manifest, candidate absent from frozen selection, modified original row, representative also selected for retirement, and forged proof all fail closed.
- A valid repeated assessment is idempotent and causes no queue mutations.
- A newly created job after the frozen selection is never absorbed.
- Explicit coverage of supported kinds; unrelated kinds remain unchanged.

Record the exact lock order and ownership transition contract needed by P07/P08. Do not invent an epoch in JSON and treat it as an active lease.

## P07 — Bridge active destination proof and paused cutover

**Limit: 45 minutes. Dependencies: P06. Scope: destination continuity, no cancellation.**

The existing materializer requires active v2 source/shared routes; retirement requires paused shared/catalog routes. A previously valid replacement receipt becomes stale across an epoch change. Do not call the active materializer under paused routes or disable its checks.

Use existing recovery/rebind behavior if it already meets these requirements. Otherwise stage durable desired destination evidence during the paused window without a runnable stale-epoch job. On activation, revalidate origin, identity, permission, immutable bytes and current epoch, then bind exactly one executable destination. Preserve applied results and remaining retry budgets. The phase must define when that durable staged obligation is sufficient for retirement; P08 may retire only after executable replacement or an atomic, fully journalled activation obligation is established. If this cannot be proven with existing routes, defer retirement rather than changing global ownership ad hoc.

Acceptance on PostgreSQL:
- Active → paused → active causes no orphaned old-epoch job, duplicate association, generation reset or repeat extraction of unchanged accepted bytes.
- Crash at each transition preserves either old work or a recoverable replacement obligation.
- Revoked grant, changed bytes, alias/identity change, exhausted destination or second pause prevents stale activation.
- Two origins coalesce only where valid; losing one grant does not erase independently authorized work.
- A dead destination is not revived just because an owner epoch changed.

Stop with a minimal state-transition table if a new ownership protocol is required; do not redesign route ownership inside this card.

## P08 — Enforce proof-gated retirement atomically

**Limit: 45 minutes. Dependencies: P07. Scope: cancellation transaction and journal.**

Modify `retire_jobs` to consume the authenticated selection, not dynamically select every legacy kind and attach a reassuring reason. Keep paused ownership, lease-drain checks, immutable original rows and idempotent cursors. Under the established lock order, recheck original job, current replacement/activation obligation, permissions and epochs before cancellation. Journal proof identity and original state in the same transaction as cancellation/cursor advancement.

Acceptance:
- Missing, stale or revoked replacement cannot be retired as superseded.
- Changing the destination between assessment and commit prevents cancellation.
- A trigger-induced failure rolls back journal, cancellation and cursor together.
- Two concurrent apply calls coalesce or defer safely; no double accounting.
- Existing retired journals remain readable; old broad plans cannot silently resume with the new semantics.
- Unrelated/new jobs stay untouched. Deferred items remain addressable even after the scan cursor moves; a scan ending does not imply all items resolved.
- A representative serving several candidates is not itself retired by another batch.

Retain table/route locking unless tests prove a safer scoped alternative; no speculative lock optimization. Test on isolated PostgreSQL plus SQLite compatibility.

## P09 — Expose safe migration commands and status

**Limit: 45 minutes. Dependencies: P08. Scope: maintenance CLI and focused operator documentation.**

Update the actual CLI in `ingestion_migrate.py` to accept the verified selection/proof inputs. Provide read-only preview, bounded apply and resume using existing conventions. The old `--reason`-only path must refuse cancellation with a precise migration instruction. Do not add a “force” bypass. Explain output as backend maintenance status, not an existing browser control.

Acceptance through the real CLI entry point:
- Preview changes no jobs/routes/proofs that authorize cancellation.
- Apply accepts only a completed verified selection and enforces P08; resume is idempotent.
- Old command shape fails safely and names the missing prerequisite.
- Results distinguish examined, replaced, retired, excluded (if supported), deferred and failed; unknown kinds are listed.
- Two batches plus interruption/restart preserve later user writes and unrelated queued jobs.
- A schema/current-version mismatch stops before mutation; credentials and document bodies are absent from output.

Update existing migration tests to assert the stronger contract; do not keep old tests that claim a free-text reason proves replacement. Additive documentation only.

## P10 — Integrate repaired boundaries on one pinned release

**Limit: 45 minutes. Dependencies: P02, P05, P09. Scope: regression/integration, not new feature development.**

Pin source hashes and use the existing retained original PDF and approved source fixture. Run source qualification → bounded listing/edition indexing → correct publication ownership → concurso admission → edital/annex association → selected text → stored facts → catalog → consultation. Reuse immutable extraction evidence when valid; if full original-PDF replay cannot finish inside the card, checkpoint it as incomplete, do not substitute synthetic evidence and call it complete.

Include the new negative cases: reject evidence between read/write; remove all selected pages; invalidate replacement proof during migration; interrupt a multi-turn reassessment; process a fresh revision after completion. Compare an independently declared expected set, not output-generated expectations. Existing source coverage limits remain explicit.

Acceptance:
- Same pinned code exercises all repaired boundaries, no GPU calls.
- Approved original content works without redundant extraction; rejected text/facts cannot become current through legacy or v2 paths.
- Job multiplicity, per-turn bounds and desired/completed states match expectations.
- Unrelated source/private account data remains intact.
- Focused regressions all pass with no required PostgreSQL skips; preserve earlier failures in receipt.

Do not rerun large database integrity/export jobs just because application code changed.

## P11 — Establish the recovery evidence and budget

**Limit: 30 minutes. Dependencies: P00. Read-only preparation only.**

Read the V12 report/receipt and locate the retained schema-36 logical archive, globals, archive manifest and compatible source image. Paths and hashes must be verified from existing receipts, not guessed. Determine whether a prior restore receipt already proves the exact relevant artifact and application recovery; reuse if valid, otherwise prepare P12.

Record artifact hashes/format, actual PostgreSQL/image compatibility, protected role handling, available disk, expected expanded size, runtime caps and existing running services. A decoded backup is not a restored server; an upgraded mutable copy is not the pristine baseline. Do not read credentials into tool output.

Acceptance:
- A restore target is uniquely task-owned, network-isolated, with no published ports or live archive mount writable.
- Preflight has enough storage for expanded data/indexes and headroom; never prune other volumes to make room.
- Selected application/archive references and counts to compare are listed in advance.
- Write concrete restore/verification commands using verified tool versions; no execution in this card.
- If predicted duration exceeds one card, define resumable bounded restore sections supported by the actual archive format, or explicitly report that a larger supervised maintenance window is required. Do not pretend arbitrary interrupted restore is resumable.

## P12 — Rehearse recovery on an independent target

**Limit: 45 minutes. Dependencies: P11 and a safe isolated runtime.**

Execute the bounded procedure from P11 against a new target only. Preserve original archives and all prior test copies. Prevent restored workers/schedulers from connecting or running; restoring database data is not authorization to replay its jobs. Use capped CPU/RAM and bounded restore concurrency; do not compete unrestrictedly with running services.

Acceptance:
- Restore command exits successfully; required schemas/objects, representative table counts, ownership/roles and selected application reads match the recorded baseline.
- Verify referenced original files by digest on a read-only archive view and private account ownership without exposing their contents.
- Run compatible application read smoke tests; no ingestion, migrations to live, model inference or network fetch.
- If upgrading the restored target for the smoke test, preserve the baseline artifact and record versions explicitly; recovery and schema migration are separate results.
- Recovery duration and actual limits recorded; target left safely stopped with a reproducible resume/cleanup description. No destructive cleanup without authorization.

If full restore does not finish within the safe budget, stop/checkpoint with exact partial status. P13 remains blocked for recovery unless P11 found equivalent valid evidence. Do not repeat the same full restore each attempt or start it silently in the background.

## P13 — Independent release review

**Limit: 30 minutes. Dependencies: P10, P12 or P11's verified equivalent evidence. No implementation.**

Review the integrated HEAD against G01–G07 and inherited V13/rollout requirements. Trace actual CLI cancellation, reader-to-write guards, bounded reassessment and recovery receipt. Verify that source/test hashes match or identify affected boundaries needing rerun. Historical unaffected tests may remain evidence, but must not be described as newly executed.

Acceptance:
- Every first-cohort requirement is passed, explicitly not applicable with evidence, or release-blocking. No unexplained skip or “done” based on a phase title.
- No hidden unrestricted retirement, unbounded history scan, or raw `accepted` shortcut on the reviewed paths.
- Current cohort expected coverage, unresolved items and compatibility route behavior are documented.
- Read-only review issues an explicit approved/blocked decision for controlled activation, not nationwide completion.

If blocked, issue one small repair card per reproduced defect with exact failing boundary. Do not recursively expand this plan or silently modify code during review.

## P14 — Prepare the controlled-activation package

**Limit: 30 minutes. Dependencies: approved P13. Documentation/command preparation only under this plan.**

Prepare verified commands and expected outputs for deploying the pinned release to the selected cohort, live preflight, ownership transition, migration preview/apply, manual refresh, two real scheduler cycles and scoped rollback. Include exact image/source/schema/policy identifiers, compatibility binary, archive baseline and operator abort criteria. Existing live integrity concerns need a real preflight; a healthy isolated copy cannot certify live storage.

Acceptance:
- Deployment authorization is separate: **do not deploy or touch running services during these cards**.
- The package inventories affected versus preserved services and bounds runtime/resource use.
- Two short staging cycles are labelled as such, not days of production stability.
- Snapshot/API/browser agree; rejected content cannot remain accessible through old snapshot/CDN URLs. Specify how existing cache paths are verified/revoked.
- Rollback preserves immutable evidence, newer account changes and unaffected cohorts; it does not restore an old database over live user writes or reactivate unfenced legacy producers.
- Coverage expansion and long-term observation remain separate from first-cohort release.

## 4. Handoff format and token discipline

Each receipt should normally be under 150 lines, excluding unavoidable exact test output. Use:

```
Card / start / deadline / elapsed:
Base and resulting commit:
Status: implemented | verified | blocked | incomplete (deployment: no)
Requirements covered:
Exact files changed:
Behavior before / after:
Commands and verbatim final results:
Failures, skips and limits:
Preserved runtime/artifact state:
Next card and exact entry point:
Strongest alternative and why rejected:
```

Run targeted tests once after final changes; repeat only for changes, failures or a specific unresolved concern. Use concise searches and bounded output. Do not dump archives, whole giant JSON receipts, all repository files or the full chat. Reuse prepared runtimes instead of rebuilding images with unchanged dependencies. No speculative extra “cleanup.”

Start prompt:

> Execute P00 only from `docs/specs/ingestion-release-gap-repair-plan.md` in the clean implementation worktree. Follow its 30-minute limit and `AGENTS.md`. Build the consolidated evidence matrix from actual code and receipts, retaining the distinction between confirmed gaps and unproven races. Do not implement fixes, alter other drafts, deploy, or disturb running services. Report exact remaining blockers and save the compact handoff.

Continuation prompt:

> Execute [CARD ID] only from `docs/specs/ingestion-release-gap-repair-plan.md`. Read its predecessor receipt and listed code. Follow its time limit, preserve other drafts and running services, add the specified regression tests for logic changes, and keep all fixes independent of any named concurso. Do not exceed the card by launching a redesign. Finish with a compact evidence-backed handoff; incomplete tests mean incomplete work.

Strongest alternative considered: rewrite the pipeline or execute one large “finish everything” task. Rejected because the working extraction/validation components would still need these migration, publication and recovery contracts, while the larger scope would make failures and completion harder to verify.
