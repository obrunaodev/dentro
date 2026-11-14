# P10 — One pinned ingestion release

**Complete locally: all 145 distinct integration/regression tests passed, with zero failures, errors or skips.** This report covers local integration only. It does not authorize deployment, source cutover or a broader release approval.

Baseline: `90b2817`, isolated worktree `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Started 14 November 2026 at 09:32:29 BRT; 45-minute deadline 10:17:29 BRT. No application code, other draft, live database, running application service, GPU configuration, dependency or image has been changed.

Final acceptance was recorded at 10:01:46 BRT, inside the limit. `release-gap-P10.json` pins the actual runtime trees, input hashes, case IDs and log hashes. `release-gap-P10-original.json` retains the current original-source receipt and all 69 supervised decision outcomes.

## P09 review

Reviewed the actual CLI, schema-checking connection and acceptance tests against P08/P09. The existing-schema connection does not invoke constructor migrations; each maintenance transaction checks the canonical fingerprint and complete version-marker set. Preview cannot stage proofs, and apply reuses P08's exact membership and transactional continuity checks. Reason-only invocation refuses before connection; resume cannot create a new plan or absorb later jobs. No P09 defect was demonstrated, so no speculative application repair was added.

The current code passed all 18 real-CLI tests again, alongside all 39 retirement-engine tests. Existing proof invalidation, PostgreSQL races, atomic rollback, runtime-role restrictions, preserved retry budgets, unknown-kind deferral and explicit legacy-manifest compatibility remain enforced.

## Original source and independent expectations

The retained official PDF is the 9 September 2025 Diário Oficial de Contas edition, SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`, 992,491 bytes and 69 physical pages. The institution, journal and calendar HTTP captures are authenticated by the existing `page-validation-v10-b-source-manifest.json`. The retained candidate-cache hash matches the R05 receipt: `49a4b682b942e65062b362c4cb275cb3e29ad41d7e67622bc88ef2419eec43c8`. Original artifacts are preserved; replay uses task-private copies.

Expected ownership comes from the existing independent `ownership-original-oracle.json`: one workspace, opening pages 22–62, annex pages 67–69 and 44 owned fact pages. Its explicit neighbour-publication exclusions and batch schedules remain checked. The original schedule states registration from 10 November through 9 December 2025; at the fixed 14 November 2026 decision clock, the expected catalog decision is `excluded / registration_closed`, with profile analysis disabled. The active catalog must be empty for this historical sample while both official documents remain consultable.

The earlier R05 ledger supplies the expected 64 accepted pages and five explicitly unresolved pages, 8/14/15/20/21, outside the target units. These expectations are declared independently of the new replay output. The runtime commit, application/collector Git tree identities, fixture hashes and expected set are retained in the task-private `pinned-release.json` and the final receipt.

The emitted source ID belongs to this isolated captured-source replay. It is not evidence of a live production cohort ID; the production-cohort identity remains unresolved under P00.

## Integrated checks

The new test uses the existing source-discovery, administrator approval, reader qualification, bounded listing, admission, acquisition, page-validation workers, edition indexing, reconciliation and fact APIs. Expected catalog/workspace/fact rows are not inserted directly. Retained extraction candidates remain untrusted until fresh supervised CPU workers validate them, under the restricted validator role. Native/layout/OCR precede retained vision candidates; no model inference or GPU execution occurs.

After the original ownership checks, the test exercises the normal v2 catalog projection and guarded catalog/chat readers. Repeated consultation must leave candidate, decision, validation-request, processing-turn and queue counts unchanged. A subprocess-boundary guard additionally refuses any attempt to launch extraction during those approved reads.

The test removes every selected page for the original document, then verifies that fact and chat readers withhold all previously derived content without deleting its stored fact history. Restoring the exact valid selections restores consultation. The final immutable worker/decision ledger must equal its pre-consultation state. Existing original-source checks also remove, reject and replace closing evidence and prove both owned units are fenced until valid evidence is restored.

A separate new regression submits a fresh revision after classification has already completed. Actual dispatch and queue turns must process it once, finish the requested revision, leave no running lease and enqueue nothing on a subsequent unchanged dispatch. It uses controlled metadata fixtures to test the queue protocol; it is not presented as original-PDF extraction accuracy.

The original-source fixture also creates a separate private account/profile and unrelated queued work. Their full saved rows must survive the workflow unchanged. Existing bounded reassessment tests retain their large unrelated-observation fixtures, restart/crash checks and per-turn budgets.

## Focused regression results

Publication commit races, empty replacement, interrupted reassessment and fresh revision:

```text
Ran 52 tests in 269.480s

OK
```

P09 CLI and proof-gated retirement, including invalidated replacement evidence:

```text
Ran 57 tests in 45.414s

OK
```

Extraction workers, including the six failures inherited by the earlier P05 checkpoint:

```text
Ran 34 tests in 27.738s

OK
```

All three batches report zero failures, errors or skips. The old P05 extraction failures and their existing repair receipt remain preserved; this phase does not rewrite that historical evidence.

An initial original-source diagnostic run passed in 542.712 seconds, including 44 facts, both owned units, all-evidence removal/restoration and preservation checks. That run preceded the stricter explicit `registration_closed`/profile assertions and the subprocess-on-read guard. It is retained as diagnostic evidence, not substituted for the final pinned test.

The final unchanged pinned original-source class, including changed-capture refusal and the complete strict workflow, passed:

```text
Ran 2 tests in 427.435s

OK
```

The final receipt confirms both `integrated_backend_verified` and `p10_original_workflow_verified`. All 44 owned fact pages and both consultation documents survive the normal path; removing every selected page withholds facts/chat while preserving stored history, and exact restoration restores access. Current historical status is `excluded / registration_closed`, profile analysis is disabled, and current active catalog output is empty. Approved consultation completes under a guard that would fail any subprocess extraction attempt. The independent original ownership oracle and final immutable decision ledger remain unchanged after these checks. The unrelated account/profile and queued job are preserved.

The final four acceptance batches total 145 distinct cases. Earlier diagnostic repetitions are retained separately and are not added to that count. No required PostgreSQL or original-input check was skipped. The full unrelated application suite was not executed.

## Isolation, decision review and remaining limits

Only the existing task-owned CPU client and disposable PostgreSQL instance are used, without published ports or GPU access. Normal integration databases use PostgreSQL; SQLite remains the unchanged immutable candidate/manifest artifact format and explicit compatibility-test target. Regression batches have nine-minute caps; the original replay retains its 15-minute cap. No large database integrity scan, restore or export is rerun.

The original input and pinned source/test hashes were checked after acceptance. The task's prior private probe script was restored, and its disposable database was stopped. Other existing containers and application services were preserved. `git diff --check` passed.

Strongest alternative: reuse only the older R05 receipt and synthetic regression results. Rejected because those cannot prove the original PDF still crosses the repaired publication and reassessment release on the current pinned code. The new replay keeps the original evidence and normal production boundaries.

This is one historical official-source sample, not nationwide coverage or a fresh live-site crawl. Five unrelated pages remain rejected, the edition index is partial, and `coverage_complete` and `source_cutover_allowed` remain false. Chat retrieval is tested; live chatbot response quality, the browser, live source availability, deployment and full database recovery are outside P10.
