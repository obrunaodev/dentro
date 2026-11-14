# Observation storage normalization and safe migration

Prepared 14 November 2026 against `0ee9457`, in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
**Status: implementation plan only. Nothing in this document deploys code, migrates data, deletes history, resumes COPY or changes a running service.** Execute one named card per request. Start with **ST00 only**.

## 1. Outcome and boundaries

Keep every existing observation ID and its run/source relationships. Replace repeated heavy text inside observation snapshots with immutable, shared content references. Existing consumers must receive the same reconstructed observation, and existing validation/permission checks must retain exactly the same authority.

The audit found 268,251,186 repeated bytes among 380,407,061 sampled page-text bytes. It also found 4,562 repeated full payloads among 8,056 observations. These totals overlap and are not a nationwide/full-table estimate. The original observations dump expands to 100,213,106,653 SQL/text bytes. That is not the current table's measured physical size.

This is a **representation migration**, not a relevance filter. Do not delete `review`, excluded, historical, failed or rejected evidence to make storage smaller. Do not merge observation IDs, remove independent origins, rewrite concurso identities, change admission thresholds or rerun OCR/Qwen. No GPU work is required.

The following remain separate:

- Storage implementation verified on tests/sample.
- A complete existing-data migration verified on a separate candidate copy.
- Recovery of a newly normalized backup into an independent target.
- Approval for live rollout, followed by actual deployment.
- The earlier incomplete P12 restore. Its original receipt must not be relabelled passed.

## 2. Evidence and existing integration points

Read these first; do not repeat the 100 GB decode just to rediscover known sizes:

- `docs/verification/release-gap-P12-observation-bloat-20261114.md` and companion JSON.
- `docs/verification/release-gap-P12-copy-benchmark-20261114.md` and companion JSON.
- `docs/verification/release-gap-P12-resume-20261114.md` and companion JSON.
- `docs/verification/release-gap-P11.md`, `v12-schema36-upgrade-20261113.md`, and the current release-gap matrix.

Verified source locations, which must be reread at implementation time:

| Existing boundary | Why it matters |
| --- | --- |
| `backend/app/repository.py`: `record_source_run`, `_persist_source_run`, `_new_observations` | Both persistence branches currently store complete observation JSON; enriched records retain document/progress evidence. |
| Same file: `observation`, `source_observations`, `opportunity_observations` | Public/internal shapes, semantic deduplication, ordering and history must survive. The listing currently fetches more payloads than it ultimately returns. |
| `backend/app/publication_storage.py` | Current per-record bound is 32 MiB. It is not cross-record deduplication. |
| `backend/app/ingestion_listing.py` | Typed V2 listing writes observations directly, bypassing the generic legacy writer. |
| `backend/app/extraction_jobs.py`, `document_links.py`, `publication_jobs.py`, `reassess.py` | Reassessment/attachment reads and creates further snapshots. |
| `backend/app/document_reference_schema.py` | Immutable document-reference guards inspect `NEW.payload` directly; document identities must remain present in metadata. |
| `backend/app/document_reference_backfill.py` | Uses byte budgets, exact payload matching and observation-before-source locking. Those checks cannot compare a reconstructed payload against a compact physical column blindly. |
| `backend/app/document_reassessment_refs.py` | Existing bounded digest/observation/URL cursor must retain its identity and bounds. |
| `backend/app/legacy_publication_validation.py`, `repository.py:put_reviewed_opportunity`, `backend/tests/test_legacy_publication_commit.py` | Current validation decisions, source permissions and read-to-commit fences remain authoritative. |
| `backend/app/postgres.py`, `ingestion_schema.py`, other schema modules | PostgreSQL runtime and additive schema allocation. Reserve a genuinely free migration number; do not renumber historical migrations. |
| `tools/recover_database.py` | Its compactor removes repeated authority entries, not repeated page bodies. Do not run it as the storage migration. |
| `backend/tests/postgres_fixtures.py` | Use isolated real PostgreSQL tests through `DENTRO_TEST_DATABASE_URL`, never a live fallback. |

There are SQL/JSON consumers beyond repository getters, including tools and triggers. A getter-only implementation is insufficient.

## 3. Chosen architecture

### 3.1 Preserve identities; share content

```text
source/run -> source_observations [same id, same run_id]
                | indexed metadata + storage format/generation
                | immutable snapshot reference when heavy text is interned
                v
          snapshot template + ordered string references
                v
          immutable text blobs shared by byte identity
                |
                v
       lossless reconstruction of original observation JSON
                v
       existing validation / permissions / facts / chat
```

An observation is still an observation. Two independent sources may share identical content bytes while retaining different observation IDs, source grants, validation decisions and histories. A blob hash is **never** an authorization or validation decision.

Do not merge or delete historical observation rows. This avoids remapping millions of foreign keys and embedded observation IDs. Repeated real source checks may retain small audit rows; the main goal is to stop cloning heavy bodies. Retry idempotency is handled separately within the same logical operation, not by reusing an unrelated source run.

### 3.2 Lossless representation

Use a versioned codec for **eligible JSON string values**, initially document page text, document text and isolated act text. Keep URLs, document digests, archive keys, source/run identities, dates, status fields, validation identifiers and all SQL-indexed metadata inline. Other text paths may be added only after their consumers are mapped and tested. These are schema paths, never institution/banca/location rules.

Default initial externalization threshold: **4 KiB per eligible string token**, versioned in the storage policy. Unknown fields remain intact and observable; do not silently strip them. Small records with no eligible value may remain inline, with a recorded policy/fingerprint, rather than paying for an unnecessary second representation.

Preserve **original UTF-8 JSON bytes**, not merely `json.loads()` equality:

1. Validate the JSON record and identify complete eligible string-value token spans. Keys are never replaced.
2. Store each original JSON string literal, including quotes/escaping, as an immutable text blob. Use SHA-256 over a documented type/version prefix and the exact token bytes.
3. Replace that complete literal with `null` in a valid JSON template. Record its template **byte offset**, ordinal, JSON pointer and blob identity in a separate manifest. UTF-8 byte offsets are not Python character offsets.
4. Reconstruct by replacing only those recorded slots with the original literals. Check template identity, offsets, complete manifest, blob bytes/digests, original byte length and original payload SHA-256 before returning the full record.
5. Parse the reconstructed JSON only after integrity checks. Its text, escaping, whitespace and field order must reproduce the original raw payload exactly.

Reference authority comes from persisted storage format/manifest rows, not magic JSON keys received from a crawler. A real user/source object containing `$ref`, `null`, or similar strings is ordinary data. Never interpret it as a storage instruction.

Use existing standard-library JSON parsing/public `JSONDecoder.raw_decode` where suitable; do not introduce an unbounded regex parser or add a dependency. Duplicate object keys or unsupported structures must produce an explicit, preserved unresolved migration record, not silent rewriting. A policy change creates a new immutable representation; it does not mutate an old manifest.

### 3.3 Proposed database model

**All new names below are proposed, not existing APIs/tables. ST01 freezes exact names before coding.**

| Proposed structure | Required information and constraints |
| --- | --- |
| `observation_text_blobs` | Typed/versioned digest PK, exact UTF-8 JSON literal as TEXT, byte length, creation metadata. Immutable body. Reuse verifies byte equality, not only caller-provided hashes. |
| `observation_snapshots` | Snapshot/representation ID, original raw payload SHA-256/length, codec/policy version, exact template and its hash, expected slot count. Unique representation for one original payload/policy; complete and immutable. |
| `observation_snapshot_strings` | Snapshot FK, ordinal, template byte offset, JSON pointer, blob FK. Unique ordinal/offset, no overlaps, complete reference set. |
| Additive observation columns | Storage format, storage policy, storage generation, original payload hash, nullable snapshot FK. Existing `id` and `run_id` never change. Existing `payload` is full JSON for inline rows and indexed template/projection for referenced rows. |
| `observation_storage_pins` | Migration/rollback ownership of snapshots which must not be reclaimed, even after switching a row back to inline storage. |
| Migration ledger | Prefer existing `ingestion_migrations` / `ingestion_migration_items` under a new storage-specific namespace; retain input identity, cursor, per-row receipts, outcomes and unresolved reasons. No history scan on startup. |
| Storage control | One explicitly owned policy/mode revision, using a proven existing control mechanism or a small dedicated row. Default read-compatible/inline-writing; normalized enforcement is a separate gated activation. No scattered environment-only truth. |

The observation's indexed template/projection intentionally keeps bounded metadata locally for existing queries/guards. Shared snapshots hold the lossless reconstruction manifest. Metadata duplication is acceptable; zero repeated bytes everywhere is not the goal.

No public arbitrary-hash blob endpoint. Access stays through existing authorized observation/document routes. Do not migrate private uploads, accounts, sessions or profiles into this content pool.

Suggested new file ownership, all **proposed**: codec in `backend/app/observation_content.py`; additive schema in `observation_storage_schema.py`; DB store/read token in `observation_storage.py`; bounded planner/convert/reverse states in `observation_storage_migration.py`; CLI in `tools/normalize_observations.py`. Keep corresponding new test modules separate by codec/store/migration boundary. These names do not authorize editing existing unrelated modules or creating another general-purpose database abstraction.

### 3.4 Concurrency and trust rules

- Prepare/tokenize/hash outside locks. Use current transaction, job lease, source/document/route fences at the publication-capable write.
- Reuse the documented existing observation/source lock order; storage locks follow that fence, with snapshot then sorted blob locks. ST01 records the actual complete order. Do not invent a contradictory order in another caller.
- Insert blobs, complete snapshot/slots, observation binding, original document references and required outbox/operation receipt atomically. No committed observation may point at an incomplete snapshot.
- Concurrent identical inserts coalesce through unique keys. Corrupt/colliding existing content is an integrity error, not permission to overwrite it.
- Referenced rows never fall back to parsing their compact template as full evidence. Missing manifest/blob, wrong generation or checksum mismatch means evidence unavailable, not accepted empty text.
- Storage control comes from trusted persisted columns/control policy. Crawler-supplied JSON fields named `storage_format`, `snapshot_id` or similar cannot select a trusted storage mode or bind someone else's content.
- Physical storage generation and semantic evidence/validation generation are different. Lossless compaction does not approve evidence or enqueue OCR. A stale writer must still recheck all original semantic/lease fences and its storage read token at commit.
- Source revocation, removed evidence, rejected pages and changed validation policy continue to withhold affected facts/chat. Shared bytes must not transfer one origin's approval to another.

### 3.5 Alternatives considered

The strongest simpler alternative is whole-payload hash deduplication plus LZ4. Exact repeated payloads accounted for only about 6.6% of sampled payload bytes, while repeated page text also appeared inside otherwise different observations. That alternative leaves much of the demonstrated amplification intact. Deleting/merging historical observation IDs is rejected because it risks both declared and embedded references. The chosen design shares heavy string content while retaining stable event identities, byte-exact rollback and bounded indexed metadata.

## 4. Execution rules and completion vocabulary

Every card below is at most **45 minutes**, including tests/reporting. Use 30 minutes where specified. Reserve the final 5 minutes for safe stop, receipt and a focused Conventional Commit. Work in the clean isolated checkout; no edits to unrelated drafts, source normalization of unrelated files, host configuration, GPU settings or running services.

For each card:

- Read only its listed boundaries and dependencies; reuse earlier receipts. Do not repeat a full archive decode, full restore or full-history fingerprint each turn.
- Real PostgreSQL for database/role/race/integration tests. Pure codec tests may run without a database. No SQLite fallback, mocked internal logic or new package without approval.
- Store one `docs/verification/observation-storage-STxx.md` receipt with commit, exact commands/results, fixture/runtime identities, scope, unresolved work and entry point. Code, tests and receipt belong in one focused commit; never invent passing output.
- If a process exceeds 10 minutes, inspect its exact progress/waits once. Stop or checkpoint a blocked task; no retry loop. If complete data execution requires more than two bounded windows, review measured throughput before authorizing another window.
- Implementation passed, sample passed, whole-copy migration passed and deployment are distinct states. Queue emptiness or a cursor reaching its ceiling does not prove integrity.
- Unresolved rows remain unchanged/available in their original representation, with an actionable reason and engineering owner. They block a claimed complete migration for the affected scope; do not ask the administrator to inspect thousands of records.

New operational commands/flags described below are **interfaces to implement**, not commands already available. Administration is initially CLI/receipts only; this plan does not promise a new browser screen.

## 5. Card order and ownership

Execute sequentially by default:

`ST00 -> ST01 -> ST02/ST03 -> ST04 -> ST05 -> ST06 -> ST07 -> ST08 -> ST09 -> ST10 -> ST11 -> ST12 -> ST13 -> ST14 -> ST15 -> ST16 -> ST17 -> ST18 -> ST19 -> ST20 -> ST21`

Owner tracks: codec/store (ST01–04); readers/fences (ST05–07, same context through commit checks); producers (ST08–10); migration (ST11–13, ST16–19); independent qualification (ST14–15, ST21); retention (ST20). If delegation is explicitly requested later, ST02 and ST03 may run separately after ST01, with disjoint files and frozen interfaces. Do not parallelize repository edits, schema-number reservation, shared lock decisions, migration/cutover or rollback on one database.

### ST00 — Inventory references and freeze the migration baseline

**30 minutes. Dependencies: none. Documentation/read-only inspection only.**

Read the evidence in section 2. Map every reader/writer and every actual reference: declared FKs, database triggers, `source_document_references`, workspace/discovery/origin ledgers, opportunities and versions, saved-user links, job payloads, reclassification markers, migration receipts and cached publication/chat references. Search code and schema by content, including tools; distinguish a reference from a mere diagnostic ID.

Record each path's full-payload need, SQL JSON paths, indexed fields, raw byte comparisons, source/decision/lease fences and responsible later card. Include `source_runs.result`: moving a full payload there would merely relocate the problem.

Determine current schema allocation and the exact complete-copy candidate. The V12 report identifies `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working` as an upgraded complete working copy, with retained integrity evidence. **That historical report is not a fresh proof that the directory is still complete, stopped, clean or unchanged.** Verify identities/state read-only and record the needed cold-clone preflight. Do not start it, clone it or use the incomplete 132-table P12 target as a complete source in this card.

Acceptance:
- One matrix assigns every discovered boundary to ST05–10 or an explicit out-of-scope preserved consumer. No unowned raw reader or reference.
- Baseline includes actual/preserved IDs, sequence identities, private-state fingerprint recipe and original observation witness; source identity is not inferred from filename/size alone.
- Existing P12 remains incomplete. Old evidence and unrelated schema issues are recorded, not rewritten/repaired.
- The source for later full-copy rehearsal is verified available or an exact source-acquisition blocker is recorded; code cards may continue independently.

Stop on dirty application baseline or material source drift; edit only this new matrix/receipt.

### ST01 — Freeze codec, projection, lock and capability contracts

**45 minutes. Dependencies: ST00. Contract only; no runtime edits.**

Produce a new storage contract implementing section 3. Freeze raw-byte and blob hash domains, policy IDs, snapshot identity, slot format, maximum record/slot sizes, error codes and legacy/reference format discrimination. Define eligible text paths and SQL-protected paths from the matrix. Unknown content remains intact. Define the storage read/commit token and the existing complete lock order.

Define a minimum compatible application capability and the write-enforcement transition. A shared global reader means location/cohort isolation cannot be assumed. Old binaries cannot safely read referenced templates; every consumer capable of seeing normalized rows must be upgraded or fenced before cutover.

Acceptance tests to specify as concrete fixtures:
- Escaped Unicode/newlines and original whitespace round-trip byte-exactly; legitimate marker-looking data is not a reference.
- A shared text blob cannot change page/source validation or visibility.
- All document identity fields used by current reference triggers survive in projection.
- Old-format rows and rows intentionally left inline have an explicit contract; referenced corruption has no inline fallback.
- Rollback target is a storage-capable binary with normalized writes disabled, not an unaware pre-storage binary.

Stop if the design needs changing acceptance thresholds, evidence ownership, geographic rules or unrelated DB abstractions.

### ST02 — Implement the lossless codec in isolation

**45 minutes. Dependencies: ST01. Proposed new codec module and pure tests only.**

Implement bounded token/span selection, template construction and verified reconstruction. Keep parsing states named and simple; use standard JSON parsing for token validation. Record offsets in UTF-8 bytes and preserve exact raw string lexemes. Do not access a DB, fetch a URL or evaluate reference-looking content.

Regression tests:
- Nested arrays/objects, emoji, accented text, CR/LF escapes, literal backslashes, escaped quotes, empty strings, null/missing fields and alternate legal Unicode escaping.
- Same decoded string with different original escaping reconstructs both originals; sharing is by exact token bytes, not a lossy normal form.
- Only eligible large value strings move; keys, URL/digest/policy metadata and unknown fields stay intact.
- Overlapping/out-of-range/reordered slots, missing slots, changed blobs/templates, invalid digest/length and unsupported format fail explicitly.
- Duplicate object keys/unsupported oversized input remain unmodified and return a typed unresolved result for migration.

Acceptance: deterministic output and exact raw-payload SHA/length match after reconstruction; no marker collision or truncation. No database changes.

### ST03 — Add PostgreSQL storage schema and constraints

**45 minutes. Dependencies: ST01. Proposed schema module, registration and PG tests.**

Reserve the next actual free migration allocation. Add the agreed tables/columns, FK/unique/check constraints, required reference indexes and immutable-body protections. Enforce format/binding consistency and complete manifests at the appropriate transaction boundary. Do not put a whole-history backfill or concurrent-index command into automatic startup transactions.

Tests:
- Apply twice to empty/current/legacy-shaped isolated schemas; old rows/IDs/user references survive with inline defaults.
- Dangling snapshot/blob references, duplicate slot ordinals, incomplete committed manifests and inconsistent referenced/inline bindings are rejected.
- Existing document-reference guards still reject foreign sources/documents and allow unchanged document identities.
- Blob/root lookup and observation-reference indexes are present; schema creation does not hydrate or scan historical payloads.

Acceptance: PostgreSQL-only migration tests pass; no historical migration renumbering or privilege change on a running server. Record large-table DDL/lock requirements for the future rollout package.

### ST04 — Implement atomic snapshot storage and verified loading

**45 minutes. Dependencies: ST02, ST03. Proposed DB store module and PG tests.**

Implement prepare/store/load primitives. Preparation occurs before locks. Insert-or-reuse verifies content bytes and immutable manifest details; binding/ref writes occur in the caller's transaction. Provide bounded/batched loading and a typed unavailable/integrity error. A shared digest must never create source/document ownership.

Tests:
- Identical heavy text across two different snapshots uses one blob; exact repeated payload/policy reuses a snapshot without reusing observation IDs.
- Two PG connections race identical inserts and commit one complete representation. Rollback/crash injection leaves no current partial binding.
- Seed corrupt/colliding stored values through a privileged test fixture: reuse/load rejects them without overwriting. Do not mock the hash function.
- Another source/user context cannot retrieve content by arbitrary blob hash; no new public endpoint is added.
- Load slots by explicit ordinal and compare observations by stable identity, not physical SQL return order. Arbitrarily reordered query results are not proof that content changed; changed declared offsets/ordinals still fail integrity checks.

Acceptance: exact bytes returned; all lookup batches bounded; no N+1 page fetch loop for a document. Preparation verifies its own reconstruction before entering the short publication transaction; do not hash/reparse large bodies while holding source/decision locks. No application writer uses this store yet.

### ST05 — Adopt compatible repository reads and metadata selection

**45 minutes. Dependencies: ST04. Repository getters and narrow listing/coverage consumers.**

Introduce the canonical observation read boundary. Preserve current method signatures, output shapes, ordering, ID/run ID fields and semantic duplicate handling. Referenced rows reconstruct before `json.loads`; inline rows retain old semantics. Metadata selection must not hydrate thousands of full document snapshots merely to return a small result page.

Audit `source_observations()` specifically: its current canonical JSON fingerprint is not necessarily the same as raw-payload SHA. Preserve its observable dedup semantics; precompute an equivalent fingerprint during writing/backfill if needed, rather than silently changing results.

Tests:
- Mixed inline/referenced rows produce the same getter/history/listing outputs as original rows, including pagination/order and independent sources.
- Required SQL metadata/index results match before/after projection; long URLs and archive/document identities are unchanged.
- Referenced corruption returns the agreed unavailable result, not a compact template masquerading as full text.
- Listing selection has a bounded hydration/query budget; getters perform no extraction or normalize-on-read write.

Acceptance: inventory rows owned by ST05 are closed with tests. Remaining raw readers stay explicitly assigned to ST06/ST07; normalized writes remain disabled.

### ST06 — Preserve classification, reassessment and commit fences

**45 minutes. Dependencies: ST05. Legacy/worker/backfill read-to-write boundaries.**

Adopt the loader in reassessment, document linking, publication jobs, exact-reference backfill and the legacy publication/commit checks identified in ST00. Replace comparisons of physical `payload` against reconstructed raw JSON with the storage-aware read token plus the existing canonical source/validation/lease checks. Never remove an existing fence for convenience.

Tests using two real PG connections:
- Compaction between assessment and commit forces a safe recheck/retry; stale work cannot become current.
- Real evidence/source/selection change still blocks a write even when bytes are shared.
- Lease expiry, removed evidence, all-pages-rejected replacement, and a newer request arriving during work retain prior P02 behavior/retry budgets.
- Exact reference backfill preserves multiple PDFs, multiple URLs/origins and its fixed-ceiling keyset cursor without scanning all payloads.
- Direct SQL JSON predicates that need text use an audited storage-aware availability/read path; null placeholders do not mean accepted, empty or missing evidence.

Acceptance: existing legacy commit/document-reference regressions pass in both storage formats. Stop rather than alter validation algorithms to make these tests pass.

### ST07 — Close catalog, chat, API, tools and raw-read bypasses

**45 minutes. Dependencies: ST06. Remaining consumer inventory only.**

Adopt verified loading in catalog/history, API/chat context, repair/verification tools and other ST00 consumers. Keep SQL metadata-only paths explicit. Add a code/contract guard that detects newly introduced unaudited raw payload decoding or full-body copying. The guard is an allowlisted boundary check, not a ban on every SQL metadata access.

Tests:
- Accepted, rejected, pending and revoked evidence has identical catalog/chat visibility before/after compaction.
- Same text from independent sources cannot donate permission; corruption withholds only dependent output while independent valid evidence remains usable.
- Old public snapshots/cache paths cannot reintroduce rejected text. No extraction, validation worker or model runs during a GET/chat context read.
- Original PDF links, ordered publication history and user-saved concurso references still resolve.
- Existing verification tools use the correct reconstructed hash where appropriate and label physical-column changes explicitly.

Acceptance: every raw-read matrix entry is closed or a release blocker. No new browser administration panel is claimed; existing API/browser behavior is qualified.

### ST08 — Normalize the generic source-run writer atomically

**45 minutes. Dependencies: ST07. `_persist_source_run`, source encoding and targeted tests.**

Behind the disabled-by-default write mode, prepare codec output and persist referenced heavy records through the common store. Keep small metadata rows inline when normalization has no benefit. Preserve source-run summaries, progress advancement, document reference population, outbox work and original semantic evidence.

Tests:
- Both progressive and non-progressive persistence branches retain the same observation/run/source/document identities and old classification behavior.
- Same PDF/page text across runs shares blobs; separate history rows remain independently addressable.
- Changed text, parser/validation policy, source authority or document identity produces the required distinct snapshot/state.
- Failure at each commit boundary rolls back run/observation/current references/outbox together.
- A cleared cursor/error field is still a real retained state where current semantics require it; it no longer needs another full text copy.

Acceptance: existing `test_observation_dedup.py` and source/document-reference tests pass; do not weaken its repeated-evidence preservation tests. No runtime flag is enabled on IAIA.

### ST09 — Normalize direct V2 writers and attachment/replay producers

**45 minutes. Dependencies: ST08. `ingestion_listing.py` and remaining write matrix.**

Route typed listing inserts and any remaining direct observation insert/update path through the same storage binding. Reclassification/attachment producers may still construct an in-memory full record, but cannot bypass persistence normalization or move full snapshots into run summaries/job payloads. Keep collector/admission behavior unchanged.

Tests:
- Typed listing, gazette origin, attachment handoff and reclassification retain correct checkpoints/grants/candidate origins.
- One observation with two files retains both references; equal bytes from independent sources stay separate; same URL later changing bytes preserves history.
- A different branch/power/location/banca in fixtures follows the same codec path without location-specific code.
- Existing reference immutability triggers remain enabled. Tampering with source/run/document identity is rejected during normalization as before.

Acceptance: no unowned production writer can create heavy inline snapshots once normalized-required mode is enabled. Schema-only source setup remains additive and does not rewrite history.

### ST10 — Coalesce retry commits and enforce the writer capability

**45 minutes. Dependencies: ST09. Operation receipt/enforcement, not cross-run history merging.**

Use or add a bounded write receipt for the same logical operation. An operation identity includes source, purpose, stable job/request/turn identity, expected checkpoint/context and input identities. A rotating lease token alone is not an operation identity. All receipt, run, observation and outbox effects commit together.

Different real source checks retain their audit history; do not attach a new run to an unrelated old run or change `checked_at` meaning. If a legacy caller has no provable operation identity, keep its separate small record and share heavy content; do not guess.

Tests:
- Crash before commit leaves nothing current; crash after commit/retry reuses that operation's original run/observation IDs and downstream work.
- Same bytes in a new authorized check preserve freshness and force-refresh generations; a newer request cannot be consumed by an old receipt.
- Concurrent duplicate commits coalesce; different sources/purposes/generations do not.
- In normalized-required mode, an obsolete/unaware writer is rejected explicitly, not allowed to append full snapshots silently. Existing job failure/retry budgets remain unchanged.

Acceptance: writer enforcement works on an isolated DB. All shared readers must be capable before this mode can be activated anywhere; an environmental flag alone is not proof of that.

### ST11 — Implement a dry-run migration planner and fixed-ceiling ledger

**45 minutes. Dependencies: ST04 and the frozen ST06 token contract. CLI/ledger only.**

Implement a new storage-migration namespace with candidate/source identity, policy, fixed observation-ID ceiling, cursor, byte/row limits, per-row outcomes and pins. Use keyset scans on IDs, never OFFSET. Dry-run reports work without mutating observations. Do not scan all history during application/schema startup.

Initial limits: at most **100 rows / 32 MiB prepared input per transaction**, **120 seconds / 20 batches per CLI invocation**. A single record above the agreed per-record budget is preserved with an unresolved receipt; no truncation or endless retry. Values may be lowered for the actual environment but not silently raised past the contract.

Tests:
- Resume across gaps, mixed formats, zero rows, changed rows and new IDs beyond the original ceiling without omissions.
- Exact cursor/source/policy mismatch refuses resume. Concurrent planner turns cannot both advance the same checkpoint.
- Dry-run does not change observation bytes, references, private data or job leases.
- Oversized/malformed rows are explicit engineering blockers, not counted as converted.

Acceptance: CLI displays remaining bounded work and unresolved IDs/reasons. Status is available in CLI/receipt only, not a promised UI route.

### ST12 — Implement the bounded historical conversion worker

**45 minutes. Dependencies: ST10, ST11. New migration worker and PG tests.**

Read a bounded turn and prepare outside locks. Under the existing fences, compare ID, run/source, raw hash, storage generation and current binding. Atomically intern content, replace only representation/projection fields, pin the snapshot and commit the row receipt/cursor. Keep every original observation/run ID and document reference. Skip/mark legitimate inline-small no-ops explicitly.

Tests:
- Two observations and two sources sharing text reduce blob count while retaining all old IDs/references.
- Crash/retry before, during and after commit cannot lose content, duplicate ledger outcomes or skip rows.
- A payload/source change after preparation loses the CAS and is re-prepared within existing bounded retry policy; it never gets overwritten with stale data.
- An unresolved row remains original and visible through its correct legacy boundary; referenced corruption never falls back to the template.
- Storage-only rewrite does not approve text, advance discovery coverage, enqueue OCR or mark pending jobs completed.

Acceptance: each committed conversion can reconstruct its original raw SHA/length exactly; receipts distinguish converted, unchanged-small, already-converted, raced and unresolved. No original table/backup is deleted.

### ST13 — Implement bounded reverse conversion and pins

**45 minutes. Dependencies: ST12. Rollback worker and PG tests.**

Reconstruct exact original raw JSON from the pinned snapshot and restore inline representation only while the expected storage generation/root still matches. Increment the storage generation; keep IDs/source/run/evidence links unchanged. Do not restore an old whole database over newer user writes. Keep pins/content until rollback is verified and its retention gate permits removal.

Tests:
- Convert -> reverse -> read reproduces original raw bytes and all reference sets.
- Newer observation enrichment, source changes, profile updates and saved-concurso writes survive; stale rollback cannot overwrite them.
- Rollback after a crash resumes without duplicated work or returning a partially reconstructed body.
- A storage-capable application can operate during mixed-format rollback with normalized writes disabled.
- Pre-storage binaries are not a safe rollback while referenced rows remain. Prove that transition is blocked rather than assume old startup code knows the new format.

Acceptance: scoped rollback passed without dropping tables, aliases or historical evidence. Old state remains recoverable and original archives remain immutable.

### ST14 — Close PostgreSQL permissions, integrity and authority races

**45 minutes. Dependencies: ST07, ST10, ST13. Integration/least-privilege boundary.**

Exercise runtime, migration and maintenance roles on isolated PostgreSQL. Immutable blob/manifest bodies cannot be changed by ordinary app users; deletion/reclamation requires a distinct maintenance policy. Direct format/binding/projection tampering cannot commit. Recheck existing trusted validation-worker grants; a storage writer does not become a validator.

Tests:
- Two-connection races for migration versus assessment commit, source revocation, new request, root reuse, rollback and lease expiry.
- A deliberately seeded corrupt blob/missing manifest cannot make stored `accepted` JSON usable through catalog/chat/legacy fallback.
- The projection bound to an observation cannot differ from its snapshot template; old raw UPDATE tools fail explicitly or use the storage-aware API.
- Reference immutability/source guards still reject forged document/source bindings. Equal text under different page decisions stays independent.
- Old producer/reader capabilities are fenced in the candidate deployment. If a current service relies on a shared superuser credential, record and solve the role/consumer separation on the candidate; do not claim a privilege fence that a superuser bypasses.

Acceptance: no first-format-2 cutover with an unqualified shared consumer. Stop on required changes to validation/ownership algorithms; create one narrow repair card instead.

### ST15 — Qualify the real sample and measure total normalized storage

**45 minutes. Dependencies: ST14. Fresh sample candidate only.**

Use the retained 8,056 real payloads and original COPY/raw hashes; do not rewrite the original sample or benchmark DB. Build a fresh fixture with correct available origin identities and explicitly labelled synthetic reference cases where the sample lacks private/user relationships. Do not claim these fixtures are a full production-reference census.

Measure before/after payload, projection, snapshot, blob and index bytes, plus cold/warm read/migration timings and peak memory. Count actual unique raw token blobs: the audit's decoded-text duplicate estimate is not an exact savings promise for the new format.

Acceptance tests:
- Every sample row reconstructs its original raw bytes; all IDs/run/source/document-reference tuples and classification outputs match.
- Combined logical projection/template/blob storage is smaller than the original inline payload baseline, counting intentional metadata duplication and slot overhead. Require at least **50% reduction in duplicated eligible string-token storage** on this duplicate-heavy sample, without truncation; if not achieved, explain the codec/policy overhead before proceeding.
- Include negative-control data with no repetition: additional logical representation overhead is at most the greater of 10% of input bytes or 4 KiB per record, with small no-op records kept inline. Record actual PG disk/index sizes separately; do not present logical-byte savings as file shrinkage.
- Repeated growth test: ten identical heavy processing snapshots do not create ten copies of the heavy text, while legitimate history remains addressable.
- New text, rejected text, independent origins and policy changes survive. No Qwen/OCR/network activity.

Acceptance: sample-qualified, not whole-data-migrated or production-deployed. Preserve raw logs and failed runs; no extrapolated whole-table junk percentage.

### ST16 — Prepare a fresh complete-copy migration candidate

**45 minutes. Dependencies: ST00 source proof, ST15. Isolated data preparation only.**

Prefer a **cold clone of the verified complete V12 working copy**, after proving it is stopped/clean, bound to the expected PostgreSQL version, and still matches the retained integrity/source evidence or a newly qualified baseline. Mount the source read-only. Copy into a new task-owned directory with no network/ports, no application entrypoint and capped CPU/RAM/I/O. Use tools/flags actually present in the image; do not assume GNU behavior or reflink support.

A cold clone is a migration test source, **not independent logical-archive recovery**. Never clone a running data directory, overwrite the original, use `pg_resetwal`, or treat the incomplete P12 target as complete. If cold-source integrity/availability is unresolved, finish an exact source-acquisition repair card before ST17; do not quietly repeat the 100 GB COPY. Code work already qualified remains preserved.

Capture the candidate's actual current private/profile/save/reference baseline, including known V12 fixture writes. Do not substitute an older schema-36 private fingerprint for newer legitimate copy changes.

Acceptance:
- Complete candidate identity, image, schema, counts, sequence values, integrity evidence and reference/private fingerprints recorded; source remains intact and stopped.
- No restored workers/schedulers run; queued rows stay inert. Original schema-36 archive and 132-table checkpoint are untouched.
- Disk headroom covers old/new representations, WAL, indexes and the rollback window. Clone/copy has a bounded resumable file manifest or stops visibly incomplete; no hidden background job.
- Apply only the additive storage migration needed for the candidate, through the actual verified version path. No fabricated current schema number or automatic full-history startup backfill.

### ST17 — Migrate existing history in bounded windows

**45 minutes per explicitly requested window. Dependencies: ST16. Data execution, no live services.**

Run only the qualified migration on the complete candidate. Allow at most 35 minutes of bounded worker turns; reserve time for receipts, consistency checks and clean stop. Persist cursor/byte counts/unresolved outcomes after every committed turn. No full-table SUM/hash/rescan after each batch. Above-ceiling new writes use the qualified normal writer and do not reset the historical cursor.

Acceptance for a window:
- Exact start/end cursor, converted/already-inline/unresolved counts, bytes processed and committed batch identities recorded.
- Reference/private fingerprints for the exercised scope remain unchanged; each converted payload retains its original raw digest.
- Simulated concurrent newer writes and restart leave no missing/duplicated work. No job retries are reset or made unlimited.
- Candidate stops safely; original sources remain untouched.

Whole-data completion additionally requires the fixed ceiling fully classified, **zero unexplained unresolved records in the claimed scope**, and all necessary post-ceiling writes accounted for by the new writer. After two windows without completion, review observed throughput/holds before another window. A passed implementation card does not imply millions of rows finished migrating.

### ST18 — Verify complete references, semantic equivalence and rollback

**45 minutes. Dependencies: whole-copy ST17 complete. Verification only, except labelled rollback fixtures.**

Compare baseline and candidate IDs/run/source mappings, every reference class from ST00, canonical aliases, saved-user links, protected private groups, job/receipt references, original-file links and sequence states. Compare sets/fingerprints, not just counts. New orphan references are forbidden; inherited problems must be reported separately rather than hidden or silently repaired.

Verify all normalized snapshots/blobs by bounded keyset passes with persisted verification receipts. Do not rehydrate all history in one API request or claim a partial hash scan covers all rows. Use raw reconstructed SHA/length for original observations and the historical observation witness; physical compact-column MD5 is intentionally different and cannot masquerade as the old baseline check.

Tests/gates:
- Original document/reference sets and all private/account ownership remain unchanged; no current user/saved data is replaced by an older baseline.
- Catalog, fact visibility, ordered history and grounded chat outputs match for accepted/rejected/revoked/unavailable cases, with no extraction on reads.
- One labelled migrated scope can reverse and resume; a newer private/user update survives.
- Every verification receipt names exact source/candidate/codec/code identities and checked ceiling. Any gap remains blocking.

Acceptance: full-copy migration qualified, still not live deployment or new-backup recovery.

### ST19 — Rehearse normalized backup and independent restore

**45 minutes. Dependencies: ST18. New target, capped resources, no live changes.**

Back up the normalized candidate with its actual schema, roles/ownership manifest, blobs, slots, pins and sequence values. Restore into another independent isolated target using the verified native one-shot lifecycle and supported LZ4 settings. Compare all preserved references/private groups and reconstructed original payload identities, not a blob count alone. Original public PDFs remain read-only and digest-verified.

If backup or restore exceeds the safe window, checkpoint immutable artifacts/completed objects and stop; **do not repeat a timed-out COPY**. Record phase-specific measured timings and actual logical/physical sizes rather than reusing the sample's speedup.

Acceptance:
- Complete normalized restore exits successfully; no missing blobs/manifests, unsupported readers, wrong owners, sequence drift or private/reference changes.
- Record the newly initialized restore cluster identity separately from the source/cold clone; a physical clone's identity is not independent logical-recovery evidence.
- Compatible application reads and rollback paths work without models, ingestion, live migrations or restored job execution.
- This creates a **new normalized-format recovery receipt**. It does not retroactively pass the old schema-36 P12 attempt. ST21 must explicitly reconcile the release recovery contract; if that contract still requires the exact old archive rehearsal, that requirement remains open.

### ST20 — Add growth budgets and guarded retention preparation

**45 minutes. Dependencies: ST13, ST18. Metrics/dry-run GC; no destructive cleanup enabled.**

Report inline versus interned bytes, unique/reused text, per-source/run amplification, pending/unresolved migration work, missing/corrupt bindings, pins and backup sizes. Counters must come from bounded writes/ledger aggregation, not a recurring 100 GB scan.

Define GC eligibility only for unreferenced internal blobs/snapshots after all observation bindings, retained revisions, validation provenance, migration/rollback pins and legal/user holds are checked. Keep observation identities, evidence and original archives. Automatic reclamation stays **disabled** until independently reviewed/authorized. Review/excluded/failed status alone is never a deletion criterion.

Tests:
- A concurrent writer taking a reference wins safely or retries; GC cannot delete content between lookup and binding. Use real PG FK/lock races, with a lock order that does not invert the writer's snapshot/blob order.
- Pinned rollback content and unresolved/rejected evidence remain available; no orphan scan broadens to another database/project.
- Dry-run receipts contain reasons/counts, no mutations. A missing blob is an integrity incident, not a reclaimable success.
- Repeated normalization leaves old MVCC/TOAST versions until PostgreSQL maintenance reclaims them. Measure reusable space separately from OS file shrinkage.

Acceptance: operational limits and retention policy are explicit. No `VACUUM FULL`, `DROP`, `TRUNCATE`, broad DELETE, archive removal or other blocking/destructive maintenance is performed. Any later physical rewrite/reclamation needs its own reviewed maintenance scope.

### ST21 — Independent review and controlled-rollout package

**30 minutes. Dependencies: ST19, ST20. Review/documentation only.**

Check every acceptance gate against the integrated commit and actual receipts. Approve or block the storage release explicitly. Prepare exact future deployment/mode-transition/rollback commands, expected results and abort conditions for Dentro only; do not execute them under this plan.

Required release gates:
- Every observation/reference class from ST00 accounted for; no unowned raw reader, old producer, old tool or trigger can bypass the storage contract.
- Whole-copy normalization and independent normalized restore passed; old recovery requirements are explicitly accepted as superseded by valid equivalent evidence or remain open. No rewriting old reports to hide an incomplete gate.
- Candidate least-privilege/capability transition proven; all global/shared consumers that can see normalized rows are compatible before the first such row is written.
- A fresh consistent **live** baseline will be taken during separately authorized rollout. Do not deploy the old V12 rehearsal copy over current live data or lose changes made since that copy.
- First stop further heavy-write amplification with the compatible writer, then run bounded compaction. Rollback keeps compatible readers active until reverse conversion is proven; never start an unaware old binary against referenced rows.
- Actual API/browser behavior, selected evidence visibility, user references and normal refresh retries are verified. Live GPU services, Cisca, BH Maps and unrelated containers/configurations are outside the change.
- Distinguish service activation, historical backlog completion and later optional GC. No automatic destructive cleanup or claimed nationwide coverage.

Acceptance: one explicit approve/block decision and, if blocked, one small repair card per reproduced defect. No recursive redesign or silent live deployment.

## 6. Completion checklist

Storage is ready only when all of these have evidence:

1. IDs, run/source origin links, document tuples, users/saves and embedded references are preserved.
2. Eligible heavy content is shared; unchanged retry commits cannot create another heavy inline snapshot.
3. Full observations reconstruct byte-exactly; corruption fails closed and does not resurrect rejected evidence.
4. Current lease/source/validation/selection fences still govern facts and chat.
5. Existing history converts and reverses in bounded transactions without losing newer writes.
6. Storage reduction is measured across projections/manifests/blobs/indexes, not inferred from a sample duplicate percentage or ordinary VACUUM.
7. A new independent normalized backup/restore passed, and the earlier P12 contract is honestly reconciled.
8. No deployment/reclamation is implied by passing code/sample tests.

## 7. Starting prompt

> Implement ST00 only from `docs/specs/observation-storage-normalization-plan.md`. Use a 30-minute limit. Map all observation payload readers/writers, SQL JSON paths, triggers, commit fences and references, and verify the exact candidate-copy identities read-only. Create only the new storage baseline matrix and ST00 receipt. Preserve existing IDs/data, original recovery archives, other drafts and running services. Do not resume COPY, normalize/delete data, run models or mark P12 complete. Conserve tokens; stop on material baseline drift and report the exact discrepancy.
