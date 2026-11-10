# Page validation architecture — bounded Terra implementation plan

Prepared 10 November 2026. Status: proposed implementation contract; no feature is implemented by this document. This plan completes the validation portion of A03. It does not replace the existing ingestion identity, authority, ownership, queue, migration or rollout specifications.

## 1. Objective

Publish one authoritative, reproducible validation decision for an immutable extracted page candidate. Planners, gazette indexing, act isolation, facts and chat must consume that decision consistently. Expensive PDF parsing and independent OCR run outside database transactions. Result commit rechecks immutable input identities, current policy and execution ownership atomically.

Page 65 is the first real example: a PDF URL wraps after an underscore; the model joins the fragments. Existing word-boundary numeric matching treats the joined filename differently and reports a missing number. An independently regenerated positional proof exists, but normal page validation deliberately still rejects it. Merely changing a Boolean or teaching each reader a different exception is insufficient.

## 2. Baseline and protected work

Read AGENTS.md, `concurso-ingestion-v2.md`, its acceptance and rollout documents, and these receipts:

- `docs/verification/ingestion-v2-a03-page-65-proof-primitive.md`.
- `docs/verification/ingestion-v2-a03-page-65-handoff.md`.
- `docs/verification/ingestion-v2-a03-assembled-replay-20261110.md`.
- `docs/verification/ingestion-v2-a03-page65-pending-proof-20261110.md`.

Planning inspected clean branch `codex/a03-integrated-20261110` at `50c2bfd`. Verify its actual head before work; do not assume deployment. The main worktree `/Users/bruno/projects/dentro` contains unrelated drafts and must not be used as the implementation baseline. Record its status and protect every dirty/untracked path. Do not reset, stage, cherry-pick into or run the dirty backend.

Create new isolated `codex/` worktrees from the chosen clean baseline. Existing temporary worktrees/private PDF files may disappear; verify availability and checksums. Keep original documents and candidate text private. Application logic must not contain the sample's institution, page number, filename, numeric token, digest or URL. Those may exist only in fixtures/evidence records.

Existing frontend can keep running at localhost:5179 against the deployed backend. Do not quietly switch it to a test database. Do not deploy as part of this implementation plan without the existing rollout gates.

## 3. Nonnegotiable design contracts

### 3.1 Separate candidates, decisions and permissions

- A candidate is immutable extraction output: PDF digest, physical page, extraction stage, text/content hash, extractor configuration and revision. Keep all candidates and history.
- A validation decision references the exact candidate and exact dependencies: baseline/native candidate, independent OCR output, positional evidence when applicable, validator revision and options. It contains accepted/rejected/unresolved outcome and reason.
- A current-selection pointer identifies the applicable decision under a defined policy. Rejection and unresolved dependency are different states. Policy changes do not mutate historical decisions.
- Validated public text does not grant permission to attach it to any concurso. Recheck institution, source/grant, act unit, account and route requirements at their existing boundaries.
- Use an existing equivalent immutable record if one exists; extend it rather than create a second competing cache. Prove equivalence in V00.

### 3.2 One decision authority

The validation worker alone creates trusted decisions through one repository boundary. Existing consumers resolve a current decision and immutable candidate; they do not repeat their own acceptance algorithm or accept a JSON Boolean supplied by a model, HTTP client or imported cache.

Hashes bind inputs and detect changes; a hash stored next to a proof does not authenticate its author. Database write permissions and application boundaries are the trust mechanism. Restrict decision insertion/update to trusted worker paths; deployment credentials/roles must match this claim. Administrator/database-owner tampering is outside normal application input trust, but imported candidate payloads and supplied receipt IDs are not trusted. Never claim a separate role exists until configured and tested.

### 3.3 Compute, then commit

1. Pin immutable candidate/dependency IDs and policy; release transaction locks.
2. Run bounded supervised PDF/OCR/proof computation using pinned bytes.
3. In one short transaction, recheck lease, route ownership, input identities and still-current desired policy/generation; store idempotent decision, selection and downstream request together.
4. A stale result may remain historical but cannot become current. Expired workers cannot acknowledge or publish it.

Use the existing lock order and transient contention exception. No PDF parsing, model call or long subprocess while holding database locks. Physical child exit must be confirmed before reclaiming its execution slot.

### 3.4 Comparison policy

Retain native -> layout -> OCR -> Qwen fallback. A validator may accept an alternative method only from independent evidence; agreement between two model answers is not independence.

For the initial URL rule, preserve the existing primitive's conservative geometry and independent checks, and require occurrence-level numeric preservation. A general canonical comparison is a sequence of explicitly evidenced transformations with source positions, not arbitrary text cleanup. Record the precise transformation used. Do not globally strip punctuation, accept numeric prefixes, remove URL/footer numbers or ignore uncertain regions. Unsupported transformations remain unresolved with reason.

Do not treat native text as infallible: conflicts between parsers must be represented as uncertainty, not blindly force the model to reproduce a native extraction error. New conflict-resolution rules are separate tested policy revisions.

## 4. Time, cost and delegation

Each task has a hard **45-minute elapsed ceiling**, including investigation, tests and receipt; shorter limits below apply. A user-authorized wave also stops after 45 elapsed minutes. Do not start every task in one turn.

- First 10 minutes: reproduce or verify existing behavior. Already passing code is recorded as verified-existing; no cosmetic rewrite.
- Check at minute 25 whether the required acceptance test is closer to passing; reserve the final 10 minutes for tests and receipt. At deadline record incomplete honestly.
- Every command gets a finite timeout and bounded input. Inspect any process at 10 minutes: status, logs, progress and resource usage. If stuck, diagnose once, make one bounded corrective attempt, then preserve the blocker. Never infinite-retry or repeatedly rerun unchanged broad suites.
- Use Terra 6.1 low/light for scoped implementation. Do not spawn agents just to summarize the same files. Maximum two implementation agents plus one coordinator/reviewer; fewer when dependencies/shared files require serialization.
- No new packages, models, databases, queue broker or GPU runtime work. All normal acceptance is CPU/recorded-response based. A live GPU test requires service inventory and preservation/restoration of BH Maps/Cisca/Dentro state under the already agreed shared-GPU rules.
- Each coherent behavior and tests gets one Conventional Commit. Stage exact paths only. No broad cleanup or formatting.

Every task receipt records task ID, base/result commits, elapsed time, touched files, exact command/output/skips, evidence type (synthetic/original PDF/isolated PostgreSQL/live), incomplete gates, deployment status and strongest alternative rejected. One compact receipt per task; no repeated long reports. A skipped integration test is unverified.

## 5. Ownership and dependencies

| Owner | Responsibility | Exclusive sequence |
| --- | --- | --- |
| Coordinator | Baseline, interfaces, schema allocation, worker/queue integration, rollout gates | V00, V01, V04, V11–V14 |
| Agent A | Comparison engine and proof | V02 then V03; retains context |
| Agent B | Consumers and evidence dependencies | V05 then V06 then V07; retains context |
| Reviewer | Read-only review of nontrivial worker/transaction/acceptance decisions | Before integration, bounded to changed behavior |

Shared `ingestion_schema.py`, `repository.py`, `worker.py`, `job_queue.py`, `main.py`, and shared storage helpers have one explicitly assigned writer at a time. Agents send interface requirements first. Schema numbers are assigned from actual clean integrated head; never hardcode the next number in advance.

```text
V00 -> V01 -> V02 -> V03 -> V04 -> V05 -> V06 -> V07 -> V08 -> V09 -> V10 -> V11 -> V12 -> V13 -> V14
```

This is intentionally mostly sequential: changing the validation contract while implementing consumers created prior failures. Safe concurrency: after V01 freezes interfaces, A may implement V02 while B read-only maps consumer adoption/tests; B starts edits only after V04. V08 replay design may be inspected during V06/V07, but implementation follows consumer integration. Do not parallelize edits to shared files.

## 6. Task cards

### V00 — Freeze baseline and map the existing contract

Owner coordinator; **30 minutes**; no dependency. Read the actual schema, writers/readers of `document_page_versions`, current page-validation rules, pinned input and stale-worker mechanisms. Locate tests by path/content rather than guessing names.

Deliver a short matrix: producer, candidate identity, acceptance decision source, downstream reader, invalidation trigger, current tests. Include `document_pipeline.py`, `document_stages.py`, `ingestion_page_cache.py`, `ingestion_page_plan.py`, `ingestion_units.py`, `ingestion_facts.py`, `ingestion_authorization_projection.py`, `ingestion_continuation_context.py`, gazette modules and workspace text readers. Verify the previously recorded list is complete.

Acceptance: clean baseline and draft inventory; complete located consumer list or explicit unknowns; existing equivalent decision/receipt storage identified. No implementation.

### V01 — Freeze interfaces and trust model

Owner coordinator; **45 minutes**; V00. Define actual candidate ID, decision ID, policy identity, dependency set, current-selection semantics, immutable content fields, resolution API and invalidation event. Specify legacy accepted-row compatibility explicitly. Define who may write decisions and how rejected imported data is distinguished.

Acceptance tests/specifications: identical inputs produce one decision; stage/config/policy change produces distinguishable input; ownership revocation remains separate; changed text cannot retain the old candidate ID; one candidate may have historical decisions under several policies. Confirm SQL/application write privileges or record required role migration. No vague 'trusted receipt' with no enforcer.

Deliver interface/data contract with example synthetic rows and mapped existing fields. No invented APIs: proposed names must be labeled proposed until implemented.

### V02 — Add immutable decision storage and resolver

Owner A with coordinator-only schema slot; **45 minutes**; V01. Implement additive tables/constraints or extend proven equivalents. Expose one resolver selecting a decision for the exact candidate and policy, without evaluating extraction again. Keep legacy consumers unchanged until their adoption task.

Acceptance on SQLite/PostgreSQL: duplicate decision insertion idempotent; immutable decision cannot be overwritten through application boundary; decision cannot point to absent/wrong-page candidate; resolver distinguishes rejected/unresolved/missing; current selection cannot silently use a different policy. Migration applied twice preserves all old candidate data and identifiers. No bulk backfill.

### V03 — Implement evidence-aware numeric comparison

Owner A; **45 minutes**; V02. Move/reuse existing `page_quality` as a pure assessment policy; integrate the URL-continuation primitive as a narrowly evidenced alternate rule. Produce a decision proposal, not a generally accepted mutable page dictionary.

Acceptance: original page 65 and retained candidate pass a freshly regenerated, digest/page-bound proof plus independent OCR; unchanged ordinary cases retain their outcome. Reject changed/omitted digits, missing duplicate occurrences, ambiguous/repeated URLs, unmatched continuation, nearby columns, malformed/oversized geometry, wrong PDF/page/hash and fabricated proof. A standalone supplied `independent_verification=true` cannot create a trusted decision. Ordinary acceptance must not masquerade as positional-proof verification. Run the original sample privately and synthetic adversarial tests.

Boundary: only URL continuation in this card. Hyphenation, table merges and locale numbers are future separate rules, not regex fallbacks.

### V04 — Commit one authoritative validation job

Owner coordinator; **45 minutes**; V03. Wire proposal generation through existing supervised CPU admission and durable queue. Pin inputs, compute outside locks, commit decision and downstream wakeup atomically. Keep old verifier job versions valid; use explicit compatibility/migration for pending jobs.

Acceptance on PostgreSQL with deterministic barriers: source/input/policy changes during compute cannot select stale decision; lost lease cannot commit/ack; crash before commit changes nothing; crash after commit does not duplicate decision/wakeup; repeated requests coalesce. Malformed output spends bounded retry; unavailable dependencies wait; unconfirmed child exit cannot free physical slot. No new GPU call for cached text. Untrusted API/cache payload cannot directly create a current decision.

### V05 — Adopt the decision in page caches and planners

Owner B; **45 minutes**; V04. Integrate the resolver into `ingestion_page_cache`, `ingestion_page_plan` and progressive `document_pipeline` readers. Replace duplicate acceptance logic only where the new decision covers it; keep stage assessment inside validator.

Acceptance: the same candidate has identical outcome through all three paths; stored URL-proof acceptance survives planning and `validation_state`; rejected candidates remain unresolved; current accepted revision is reused without PDF/OCR work on each read; wrong policy/hash/decision cannot mark page complete. Legacy compatibility is tested, not assumed. A Boolean in imported page JSON is insufficient for new-policy acceptance.

### V06 — Adopt decisions in units, facts and continuation

Owner B; **45 minutes**; V05. Update direct SQL acceptance consumers and page references to pin candidate+decision IDs. Use one bounded join/query abstraction rather than one query or parser invocation per page. No change to who owns an act/document.

Acceptance: mixed native/layout/OCR/vision units resolve correct page text and citations; page65 URL rule can produce facts through the actual worker path; continuation uses exact validated predecessor revision. Revoked grant refuses association despite valid text. Altered page text/decision/policy invalidates dependent work. Independent official evidence remains usable. Test SQLite and PostgreSQL and preserve existing table-continuation regressions.

### V07 — Adopt decisions in gazette indexing and stored text access

Owner B; **45 minutes**; V06. Gazette indexing and edition completeness resolve selected validations; workspace/chat text uses the same permitted validated revision. Keep listed/indexed/categorized state separate.

Acceptance: accepted page65 is usable by the index and owned-unit/fact path, not just a helper; later-page native work continues while another page waits. No page is counted accepted solely because a proof exists. Changed validation retracts completeness; wrong issuer/boundary remains unresolved even with readable text. Chat returns only allowed stored passages and cannot trigger unrestricted extraction. A complete extraction is not a claim of complete act segmentation.

### V08 — Versioned invalidation and bounded replay

Owner coordinator with B; **45 minutes**; V07. Track which acts/facts/projections depend on changed candidate selections and validation decisions. Reuse existing replay events/guards, adding the exact decision dependencies needed. Treat rejected-to-accepted and accepted-to-rejected transitions explicitly.

Acceptance: one changed page does not re-extract 69 unchanged pages; old act/fact decisions are fenced and reprojected before replacement publication; same outcome under a new policy does not cause path-based job amplification. Independent evidence survives. Test >32 peer staging, source pause/revoke/resume, alias merge, interrupted cursor and changed inputs during release. Lock-order/transient contention tests must pass PostgreSQL. One failed page cannot starve unrelated work.

### V09 — Preserve and migrate legacy decisions

Owner coordinator; **45 minutes**; V08. Bounded dry-run then bounded application on isolated test data. Retain old extraction and validation history. Existing accepted data is not implicitly promoted to the new policy: expose an explicit legacy policy or schedule required revalidation. New jobs target latest needed policy without resetting exhausted budgets indefinitely.

Acceptance: apply twice and restart halfway without duplicates; queued old-verifier jobs finish safely or are explicitly superseded with necessary replacement; private uploads/account references unchanged; no newly accepted proof is inferred from self-hash or old Boolean. Invalid legacy cache remains visible with a reason. One existing explicit model retry is not displaced by automatic CPU rechecks.

### V10 — Real original-PDF vertical replay

Owner B/coordinator; **45 minutes**; V09. Use the privately retained SHA-verified original 69-page TCE PDF and actual cached responses. First verify every accepted candidate/decision through the production resolver, including the page65 worker. Then run the existing replay/index/unit/fact/projection path.

Acceptance: all 69 physical pages have justified current validation or explicitly report unresolved pages; page65 accepted via regenerated positional evidence, not setup SQL. Full test inserts no expected catalog rows. Prove the actual edital on physical page22 excludes preceding unrelated audit and that the page67 annex belongs to the proper edition. Verified official source/reader and boundary evidence is mandatory for catalog assertions. The existing synthetic recipe generating 301 act rows cannot satisfy this gate.

If real-source configuration is missing, stop with exact missing evidence and split source-recipe verification into its own authorized task; do not spend the whole budget tuning the model. Cached OCR/Qwen outputs are reusable but must pass the new trust boundary. Live GPU inference is optional and last resort, never a substitute for ownership evidence.

### V11 — API/browser behavior and failure visibility

Owner coordinator; **45 minutes**; V10. Extend existing coverage/detail UI only as necessary to distinguish extraction pending, validation unresolved, validation rejected, act-boundary unresolved and projection pending. Provide source/time/reason and real retry/dependency behavior; no developer implementation jargon in user-facing copy.

Acceptance: API and browser agree on accepted/unresolved page counts; rejected-to-accepted transition updates progress without full-page reload; failed page stays visible; catalog/details/doc/chat/history/profile/admin guard stale evidence during replay. Recheck no-store responses and race behavior across snapshot publication. Do not claim browser testing from API-only tests. Preserve saved account scope.

### V12 — Isolated production-copy upgrade and rollback

Owner coordinator; **45 minutes execution**, separate bounded provisioning task if needed; V11. Require a verified disposable copy and recoverable baseline. The only old C12/C13 copy must not be mutated without rollback. If cloning exceeds this window, checkpoint preparation and report before starting it.

Acceptance: actual schema migration twice, bounded validation backfill interrupted/resumed, representative legacy rows resolved, user references unchanged; rollback changes current selection/publication under a new revision without deleting immutable evidence or restoring a whole old DB over later writes. Resume does not repeat unchanged PDF extraction. Capture actual query plans and transaction duration on production-shaped data. This is a deployment gate.

### V13 — Independent release review

Owner reviewer/coordinator; **30 minutes**; V12. Review changed boundaries and exact integrated release, not a collection of different worktree test results. Verify there are no remaining direct new-policy acceptance shortcuts and every failed/skipped test is disclosed.

Acceptance: acceptance matrix for V01–V12, clean release hash, no broad unfinished drafts, migration and rollback commands actually exercised, official-PDF vertical result, known source coverage limits and runtime service inventory. If a critical finding appears, assign one small repair card; do not launch another unbounded redesign.

### V14 — Controlled activation

Owner coordinator; **45 minutes**; V13 and existing rollout authorization/gates. Deploy pinned release to one validated source cohort with a tested recovery path. Preserve shared service states and single ownership of public resources.

Acceptance: release/schema/policy IDs recorded; manual refresh and two bounded scheduler cycles do not duplicate extraction/validation; new snapshot and direct API agree; rollback/retry controls work. Old static snapshots/CDN paths must be verified inaccessible or invalidated where they can bypass current validation; no-store cannot revoke old cached copies. Short test cycles are not days of production stability. National coverage remains a separate claim.

## 7. Definition of completion and escalation

The validation architecture is complete for the initial cohort only when one original PDF passes the authoritative decision worker, all consumers, act/fact ownership, replay, API/browser and production-copy gates on the same integrated release. Page65 helper success, an accepted Boolean, or hundreds of passing unrelated tests do not satisfy it.

If a task cannot finish within its ceiling, save a small escalation packet: reproduced input/hash and expected behavior; exact failing command/output; affected functions and lock/authority relationships; alternatives tested and why they failed; smallest safe unresolved decision; acceptance tests needed. Do not spend another full window on the same unchanged failure without a new hypothesis. In particular, escalate occurrence-level canonical comparison, authority changes during publication, or a lock-order redesign to a higher-reasoning review before implementing speculative exceptions.

Strongest alternative: add URL exceptions to every reader and reparse PDFs on demand. Rejected because consumers can disagree and expensive verification can hold database locks. A trusted immutable decision boundary keeps validation reproducible while permitting cheap, consistent reads. This plan intentionally does not promise to accept every malformed PDF: it must reliably accept supported evidence and retain explicit unresolved outcomes for the rest.

## 8. Starting prompt for Terra

> Read AGENTS.md and docs/specs/page-validation-architecture.md. Execute V00 only, within 30 minutes, protecting all dirty drafts. Verify the clean baseline and map the actual producer/consumer contract. Do not implement schema or proof acceptance yet. Return the smallest contract decisions required for V01. After V01 is reviewed and its interfaces are frozen, follow the dependency order; keep dependent tasks with their original agent. Use Terra low/light, bounded commands, exact test receipts, and no production or GPU changes during assessment.
