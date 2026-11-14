# Observation storage contract — ST01

Frozen 14 November 2026 against `5d53585`, after the ST00 source inventory.
**Specification only: the format, tables, interfaces, locks and capabilities below are requirements for ST02–ST21, not implemented or deployed features.** Existing services, databases and observations remain unchanged.

This contract specializes section 3 of `observation-storage-normalization-plan.md`. Its source census is `../verification/observation-storage-baseline-matrix.json`; its readable reference/SQL inventory is the companion `.md`. All 117 mapped boundaries and indirect consumers remain assigned to ST05–ST10. The contract does not replace those inventories or authorize wider refactoring.

## 1. Invariants

1. Preserve every observation ID, run ID, original check clock, source relationship and declared/embedded reference. Do not merge historical rows, remap opportunities, remove evidence or move full bodies into run/job JSON.
2. A storage conversion changes representation only. Reconstructed UTF-8 JSON bytes must exactly equal the original bytes, including whitespace, key order, escaping and line endings. JSON-value equality alone is insufficient.
3. Sharing bytes never shares approval. Source permissions, document digest, candidate/decision IDs, required validation policy, selection generations, owned units, leases and route epochs retain their existing canonical checks.
4. Do not invoke normalization, context recovery, assessment, PDF refresh, OCR or Qwen during historical storage conversion or a read. New ingestion keeps its existing preprocessing before storage preparation.
5. Referenced content has one verified read path. Its compact `payload` is a metadata projection, never a complete fallback record.
6. Keep unresolved historical input intact in its current representation. A recorded unresolved ID/reason is an engineering task and blocks a claimed complete migration of that scope; it is not an administrator's manual content-review queue.

Only existing official-source observation bodies enter this pool. Private uploads, account/profile/session data and their ownership remain in their existing stores. Storage normalization is not permission to copy them into a globally shared content pool.

## 2. Exact input and policy

The codec consumes the existing serialized observation, not an object re-encoded from `json.loads`. UTF-8 encoding/decoding is strict; BOMs, actual NUL bytes, malformed JSON, non-finite numbers, duplicate object keys, unpaired Unicode surrogates and a non-object root are unsupported codec inputs. Existing unsupported rows are retained byte-for-byte and receive an unresolved migration receipt; this does not redefine the legacy reader's behavior or discard an old row.

Use a bounded structural walk and standard-library public JSON parsing APIs. Numeric tokens and strings outside selected spans are copied, never reformatted. Standard-library `decimal.Decimal` may validate numeric values without rounding/re-encoding them. Do not use an unbounded regular expression as the structural parser or introduce a package.

The normative policy descriptor is in `observation-storage-v1-fixtures.json`, adjacent to this file. Its `policy` object freezes:

| Property | Value / meaning |
| --- | --- |
| `format_version` / `codec_version` | `2` / `1` for referenced records; physical inline format remains `1`. |
| Eligible paths | `/documents/*/pages/*/text`, `/documents/*/text`, `/act_text`. Each `*` matches an actual array index only, never an object key. Only string values qualify. |
| Externalization threshold | At least **4096 bytes** in the complete original UTF-8 JSON string literal, including its two quotes and escapes. Not decoded character count. |
| Maximum original/template/blob bytes | **33,554,432** each (32 MiB). This preserves the current `publication_storage.MAX_RECORD_BYTES` bound. |
| Maximum depth | **64** object/array containers, with the root at depth 1. |
| Maximum visited values | **1,000,000**, counting the root and every array element/object value once; object keys are not values. |
| Maximum slots / pointer | **8192 slots** per snapshot; **2048 UTF-8 bytes** per JSON pointer. |
| Unknown paths | Retain verbatim, regardless of size; no recursive “all text” heuristic. |

An eligible value below the threshold stays inline. If no value qualifies, store an explicit inline result, not an empty snapshot. An input beyond a bound is not truncated, split silently, repeatedly retried, or called converted. A changed bound/path/codec is a new policy ID; old supported policies remain readable. A storage policy is separate from the PDF validation policy and cannot approve a page.

In referenced mode, externalize **every** eligible value at or above the threshold, in original token order. Do not choose a nondeterministic subset or stop at the first N slots to fit a budget: exceedance produces an explicit unresolved result. One original byte string and one policy therefore have one deterministic representation.

Preserve stricter existing producer budgets: for example `ingestion_storage.encode` currently caps typed ingestion JSON at 1 MiB. The 32 MiB codec ceiling does not raise that limit. That encoder also has its own semantic identity rules; do not use it to hash the potentially larger storage manifest or replace its existing identity protocol.

### Protected projection

Replacement removes only the complete selected string token and inserts the four ASCII bytes `null`. All arrays, object keys, other values and surrounding bytes survive unchanged. The following are protected even when large:

- Top-level `url`, `focus_opportunity_id`, contest identifiers, dates/statuses, source definition/revision, geography, powers, branch and diary origin/isolation fields.
- Every document's `url`, `sha256`, archive key, media type, status, unit/act identity, page number, validation/candidate/decision/policy IDs, selection generations, page bounds and ownership evidence.
- Assessment/category/role status/missing-evidence metadata used by coverage/publication queries.
- Every `ingestion_discovery.SEMANTIC_FIELDS` member and its contents: record key/type/locator, title, URL, institution, publication dates, excerpt, contest metadata, links, field/authority/unit/boundary evidence, document URL, reader issues, HTML decoding and menu membership. Also retain `listing_evidence`, `source_record_url`, `workbook_url`, `sheet`, `row` and hierarchy provenance.
- Any other path in the ST00 matrix, or an unknown future field. A field is not eligible merely because it is long or resembles text.

The SQL page-text availability predicate in `reassess._candidate_batch` is **not** preserved by `null`. ST06 must replace it with a tested storage-aware availability/read path before referenced writes are enabled. The availability of a stored token is not acceptance of its text. ST05 must preserve the existing semantic deduplication fingerprint; raw SHA-256 is not its replacement.

## 3. Hashes and representation

All digests are lowercase 64-character SHA-256 hex. Every byte count and offset is a UTF-8 byte count, not a Python string index. No newline is appended implicitly.

Define `C(x)` as UTF-8 of `json.dumps(x, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)`. Hash descriptors contain only the specified strings, integers, arrays and objects, not floats. Reject booleans wherever an integer is required.

| Identity | Exact preimage |
| --- | --- |
| Original payload | Original raw UTF-8 JSON bytes, with no prefix. |
| Template | Exact template UTF-8 bytes, with no prefix. |
| JSON string blob | `b'dentro:observation-json-string:v1\0' + literal_bytes`. The literal includes quotes/escaping, not decoded text. |
| Storage policy | `b'dentro:observation-policy:v1\0' + C(policy)`. |
| Snapshot | `b'dentro:observation-snapshot:v1\0' + C(snapshot_descriptor)`. |

`snapshot_descriptor` has exactly `format_version`, `codec_version`, `policy_id`, `original_sha256`, `original_bytes`, `template_sha256`, `template_bytes` and `slots`. A slot has exactly `ordinal`, `byte_offset`, `json_pointer` and `blob_sha256`. Slots are ordered by ascending template byte offset, and ordinals are consecutive from zero. Store the same descriptors in immutable rows. Observation/run/source identity is deliberately absent from the content hash; it remains on each independent observation binding.

The template is valid JSON and has the same object/array structure as the original. Each recorded offset must point to an entire `null` value at that exact JSON pointer; the span length is exactly 4 bytes. Offsets are measured in the **final template**, after all replacements, not in the original input. Pointers use RFC 6901 escaping (`~0`, `~1`), canonical decimal array indexes without leading zeros, and the complete concrete eligible path. Slots cannot overlap or refer to a key, another null, a marker-looking object or an ineligible path.

Reconstruction walks the template in order and substitutes only recorded null spans. It verifies policy support, descriptor/root identity, template length/hash, slot count/ordinals/positions/pointers, blob kind/length/hash and literal validity, then original length/hash. Parse the complete result only after those checks. Distinct escape spellings for equal decoded text intentionally have different blob hashes.

Query row order is not integrity: sort slots by declared ordinal before validation. Missing/duplicate/changed ordinals are integrity failures; randomly returned SQL rows with unchanged valid ordinals are not. There must be no N+1 per-page query loop: slot/blob fetch batches are at most **128 unique blob IDs**, with total reconstructed bytes bounded by the per-record limit.

The ordinal/offset manifest is bounded independently of blob bodies: encode the exact `slots` array with `C`, and reject more than **18,874,368 bytes** (18 MiB), before hashing or storing it. Slot queries return at most **128 rows** per batch as well as the 128-unique-blob bound. This prevents a repeated blob from bypassing a row/query budget. These manifest/query bounds are in the policy descriptor and therefore change the policy ID if revised.

The adjacent fixture manifest contains reproducible synthetic inputs and expected identities. It is a contract vector, not a claim that an implementation already passes.

## 4. Logical database schema

Names below are frozen; SQL types, indexes, constraints and privileges are implemented in ST03/ST04. No migration number is reserved here. At ST01 the highest source marker is 60; the implementer must inspect allocation again and select the actual next free version without rewriting historical migrations.

| Structure | Required fields and constraints |
| --- | --- |
| `observation_storage_policies` | `policy_id` PK, `descriptor` exact `C(policy)` text, creation metadata. Immutable. Registration does not activate a policy. |
| `observation_text_blobs` | `blob_sha256` PK, `kind='json-string-v1'`, `literal` TEXT, `literal_bytes`, creation metadata. Immutable; length check uses octets. A reused hash must have identical bytes and kind. No BYTEA/hex COPY expansion. |
| `observation_snapshots` | `snapshot_id` PK, `format_version`, `codec_version`, policy FK, `original_sha256`, `original_bytes`, exact `template` TEXT, `template_sha256`, `template_bytes`, `slot_count`. Unique `(policy_id,original_sha256)` representation; exact reuse verifies the complete immutable representation, not just that pair. |
| `observation_snapshot_strings` | Snapshot FK, ordinal, byte offset, JSON pointer, blob FK. PK `(snapshot_id,ordinal)`; unique offset and pointer within snapshot; nonnegative ordinal/offset and bounded lengths/count. |
| `source_observations` additions | `payload_storage_version` default 1; nullable `payload_storage_policy_id`; `payload_storage_generation` default 0; nullable `original_payload_sha256`, `payload_projection_sha256`, `payload_snapshot_id` FK. Existing `id`, `run_id`, `payload` retained. |
| `observation_storage_pins` | Snapshot FK, `owner_kind`, `owner_id`, creation metadata; unique snapshot/owner tuple and owner lookup index. No automatic expiry. A rollback/migration owner releases its pin only through its reviewed procedure. |
| `observation_storage_control` | Singleton `id=1`, `mode`, monotonic `revision`, registered `write_policy_id`, required capability, receipt/actor/time. Fail closed for invalid/missing control on a storage-enabled schema. |
| Existing migration ledger | Storage namespace `observation-storage:<migration-id>` in `ingestion_migrations`; per-observation identity/outcome in `ingestion_migration_items`. Keep existing document-reference namespaces and receipts separate. |

ST03 must enforce immutable bodies, FK/binding consistency and complete manifests **by transaction commit**, including rejection of a dangling/incomplete snapshot even if inserted directly. FK existence alone does not prove slot completeness. Content, slots, observation binding, exact-document references, operation receipt and required outbox effects commit together in the caller's transaction. A failure rolls them all back; no separately committed staging store is introduced.

Projection equality with the immutable template and preservation of document identity must be enforced. Existing source/document immutability and population triggers remain enabled. Do not rely on a caller-provided hash to authorize an update or require a new database extension for hashing. Integrity verification occurs before binding through the trusted writer boundary; the DB prevents mutation/bypass of that boundary. Qualify actual application roles, not only a cooperative Python function.

### Physical format discrimination

| Format | Meaning and permitted reads/writes |
| --- | --- |
| Version 1, legacy | `payload` is the complete original serialized record; snapshot is NULL. Old rows may have NULL policy/hash hints and generation 0. No startup history hashing/backfill. |
| Version 1, evaluated inline | Complete original payload; no eligible value or explicit inline-writing mode. Optional registered policy/hash hints describe this exact generation. An unchanged-small receipt is a real no-op, not a converted snapshot. |
| Version 2 | Complete immutable snapshot binding and non-NULL matching policy/original/projection hashes; physical `payload` exactly equals snapshot template. Never infer this from JSON keys. |
| Other/inconsistent version | Explicit unsupported/integrity error. Never infer legacy mode because a field, table or blob is missing. |

All payload or binding changes monotonically increment storage generation, including direct legacy updates on the upgraded schema. Representation conversion does not increment semantic evidence/selection generations or release rejected text. Legacy inline updates invalidate stale hash hints; a referenced row cannot accept a payload-only update that leaves its old binding current. ST03/ST10 must enforce this with actual DB privileges/guards.

## 5. Prepared input, verified reads and commit token

Proposed internal interfaces are frozen by responsibility, not invented as existing functions:

- **Prepare:** strict input validation, token spans, hashes, template, slots, self-reconstruction and immutable descriptor, before obtaining publication/source/job locks. Return original bytes plus bounded prepared content or an explicit inline/no-op/unresolved outcome.
- **Store/bind:** accept only trusted prepared input, join the caller's open PostgreSQL transaction, check current storage control, acquire the nonblocking content locks below, insert-or-verify immutable content, bind without changing event identity. It never opens/commits an independent transaction or assesses evidence.
- **Load:** read an observation's trusted columns and parent identity; reconstruct/verify referenced content or read complete inline bytes; return the existing full DTO plus a private storage token. Never write, repair, extract, or run a model. Public API DTOs keep current shapes; no arbitrary-digest blob endpoint.
- **Recheck token:** under the current write transaction compare exact storage binding/parent identity and original canonical evidence/lease/source/route fences immediately before the first publication-capable write. No expensive rehydration/hash under those locks.

The opaque token binds observation ID, run ID, source ID, parent `checked_at`, storage version/generation, storage policy, snapshot ID, original SHA/byte length and projection SHA. Include every other parent value the caller actually relied on. For legacy inline rows without trustworthy hashes, retain the exact physical bytes privately and perform the existing byte-length **and byte-equality** CAS; do not accept a NULL payload as a successful comparison. Do not serialize those bytes into a job, log or public token.

The token is produced from verified database content, never trusted incoming `accepted` JSON/client fields. A hash hint is usable only with enforced generation/binding consistency. A storage change after assessment causes bounded reprepare/retry even if reconstructed text is unchanged. A permission, document policy, decision, unit ownership or lease change blocks publication independently of this storage token. Separate persistence/materialization transactions recheck at both publication-capable boundaries.

For a raced read, compare the observation binding again: if it changed during content retrieval, report `storage_changed` and use a bounded fresh read; if unchanged and a required object is missing/corrupt, fail closed. An old, no-longer-current snapshot being reclaimed must not be mistaken for corruption of the new binding. A normal read uses one bounded content-query snapshot or equivalent consistent selection, not unrelated unchecked page queries.

## 6. Existing lock paths and the nonblocking extension

There is **no verified single total lock order across all existing producers**. The actual paths below differ. Preserve each path and its existing helpers; do not reorder route, discovery, resource or job locks just to fit the content store. These rows describe the relevant complete observation transaction sequence, not a claim to audit every unrelated database lock in the application.

| Current path / verified helpers | Existing sequence that the store must preserve |
| --- | --- |
| `repository._persist_source_run` | Begin; optional `verify_lease` (route guards then live job row FOR UPDATE); reclassification/dedup checks; source-run insert; observation insert (document-reference triggers share-lock parents); typed `retain_record` discovery locks, or workspace/link-resource/outbox work; document/version/retry/checkpoint/invalidation/inventory writes; commit. Both progressive and batch insert branches are covered. |
| `ingestion_listing._commit_page` | Route guards; authority/channel qualification; listing request FOR UPDATE via `_context`; hierarchy/reader checks; source-run insert; records sorted by record key: observation insert **before** `retain_record` key lock; candidate jobs after record/channel work; `verify_lease`; checkpoint/finish; commit. |
| `ingestion_discovery.retain_derived_record` | Caller prefix; `retain_record` obtains sorted discovery advisory keys/record rows **before** deciding whether to insert observation; observation insert/reference triggers; semantic binding; caller tail/commit. This is the reverse of typed listing around the observation insertion. |
| `ingestion_gazette._checkpoint_edition` derived path | `_index_context(lock_execution=False)` obtains route/authority/reader and edition discovery fences; `_lock_act_records` obtains sorted derived record keys; `_index_context` repeats context and locks resource-state row then indexing row then `verify_lease`; page/boundary/replay proof, native/link cache and repair-job writes; derived source run/`retain_derived_record`; candidate jobs; indexing/queue checkpoint; commit. Preserve caller-specific proof locks. |
| `document_reference_backfill._commit_batch` | Migration ledger FOR UPDATE/CAS; observation FOR UPDATE exact read-token CAS; matching source-run FOR SHARE; reference insert/savepoint with current reference guards; per-row receipt/cursor; commit. |
| `repository.put_reviewed_opportunity` | Begin; manual replay path takes pool shared advisory 74201946 then catalog-state FOR UPDATE; optional lease guard; observation/current proof; document validation shared **try** lock and current selections; registry source FOR SHARE and scoped resource/grant checks; earliest evidence/catalog/version write; commit. Storage token check must not remove or move those canonical checks. |

Existing document validation namespace is `page-validation-document:`; `lock_document_validation` already uses a shared try-lock because a source reader may own evidence rows. Existing route helpers sort route IDs and lock their namespaced keys. Discovery keys are sorted by `lock_record_keys`. Do not replace these namespaces or alter their blocking semantics in a storage change.

Transitive helper tails remain part of these paths: `record_workspace` obtains its workspace-identity advisory key, upserts workspace/publication/document rows and merges compatible aliases; `register_link` takes the normalized-URL advisory key, inserts/resolves the resource, takes its row FOR UPDATE, records origin and then enqueues jobs. `store_linked_resource` takes resource row before route/lease/job checks. `retain_hierarchy_page` checks ancestor proof then creates/locks the hierarchy head before its generation update; other declared reader modes dispatch to their existing head helpers. Registry channel binding keeps channel/alias advisory and row locking inside its existing helper. Reference insertion's trigger holds observation and run parents FOR SHARE. No storage caller bypasses or reorders these helper operations, even when it has already obtained a storage try-lock.

### Frozen new lock protocol

**Every new content-store advisory lock is a transaction-scoped try-lock. No blocking content-store advisory lock is permitted.** This prevents the store from adding a wait cycle between the different prefixes above. In particular, writer A may own a new blob before needing a discovery key that writer B already owns; B must abort on the busy blob, rather than wait for A.

For each store/bind operation, after its existing caller prefix:

1. Try a shared control lock; read/verify singleton mode/revision/write policy.
2. Try the snapshot lock; for a known batch, use sorted snapshot IDs.
3. Try blob locks in sorted digest order; insert-or-verify immutable bodies/manifest.
4. Bind the observation, allowing its existing document triggers; continue the unchanged semantic/outbox/checkpoint tail.
5. Recheck lease/token/canonical evidence at the caller's existing publication boundary; commit all effects together.

New advisory key is the signed big-endian integer from the first 8 bytes of SHA-256 of `b'dentro:observation-storage-lock:v1\0' + kind_ascii + b'\0' + identity_ascii`. Kinds are `control` (identity `singleton`), `snapshot`, `blob`. Shared/exclusive refer to control read versus transition; content mutations use exclusive try-locks. These advisory keys are serialization aids, not content identity; a 64-bit collision causes conservative contention, never reuse based on a shortened digest.

On any failed try-lock, **roll back the entire caller transaction** and raise the existing contention boundary with code `storage_contention`. Do not catch it in a savepoint and keep other writes/locks, reset attempts, consume a newer refresh generation, or yield forever. Preserve existing bounded retry/lease budgets. Set a bounded local lock timeout for unexpected unique/FK/privileged-row conflicts; restore it before unrelated caller tail work. ST04 must measure/qualify a timeout no greater than **1 second** for the new storage SQL section. A store-level timeout is the same whole-transaction retry outcome, not a corrupt-content diagnosis.

Multiple observations in one transaction may extend the acquired set; all such acquisitions remain try-only, so they add no blocking edge. Prefer sorted bulk acquisition when already prepared; do not require a new source batch algorithm. All legitimate storage mutations, capability transitions, pin changes and future retention must participate. Direct privileged repair outside the protocol requires the separate isolated maintenance procedure, never a runtime bypass.

For read-to-write consumers, prepare/hydrate outside locks; token recheck takes observation FOR SHARE (FOR UPDATE for conversion) then matching parent run FOR SHARE at its existing boundary. If these added row locks would invert a verified caller prefix, use bounded NOWAIT acquisition and whole-transaction contention retry rather than creating a new wait edge. ST06/ST14 must demonstrate both directions with two real PostgreSQL connections; this document is not that proof.

Retention is **disabled** in this release path. A later reviewed retention worker uses two separate bounded passes: snapshot try-lock/recheck bindings and pins/delete snapshot slots/root, then blob try-lock/recheck remaining FKs/delete orphan blob. It must never hold a blob lock while acquiring a snapshot lock. Readers/pins/reverse conversion must be qualified before activating any collection.

## 7. Stable errors and evidence handling

| Code | Meaning / handling |
| --- | --- |
| `storage_changed` | Binding/parent/control input changed after preparation. Abort stale write; bounded fresh read/reprepare within the existing operation budget. |
| `storage_contention` | New try-lock or bounded lock acquisition could not finish. Roll back entire transaction; retain existing retry accounting. |
| `storage_unavailable` | Unchanged referenced binding needs a missing snapshot/slot/blob. Withhold dependent content; preserve ID/hash/error receipt for engineering repair. |
| `storage_integrity_error` | Wrong bytes/hash/template, incomplete or inconsistent manifest, collision/reuse mismatch, illegal binding. Never overwrite/fallback/approve. Preserve original available evidence and report the dependent IDs. |
| `storage_unsupported_format` | Unknown format/codec/policy or incompatible schema/capability. Refuse that operation; do not assume inline mode. |
| `storage_unsupported_input` | Duplicate keys, malformed/unsupported shape or Unicode in historical codec input. Keep original row and record unresolved reason. |
| `storage_budget_exceeded` | Record/depth/token/slot/pointer/batch budget exceeded. Preserve row, unresolved receipt; no truncation or endless automatic attempt. |

Errors/receipts expose observation/run/source identifiers, storage generation, policy, snapshot and safe expected/actual lengths/digests, not raw text or credentials. Status initially lives in CLI output and `ingestion_migration_items`/verification receipts; there is no new browser review page. Engineering owns investigation/repair. Corrupt shared bytes withhold every actually dependent output, while independently valid origins remain usable through their canonical checks. No read launches extraction to hide corruption.

## 8. Capability, activation and rollback

Minimum application capability is **`observation-storage-v1`**, meaning support for inline format 1 and referenced format 2, registered codec/policy handling, verified loader, private commit token, all mapped SQL/read consumers and atomic writers. It is an explicit tested release capability, not a crawler JSON flag or an environment-variable promise.

| Persisted mode | Meaning and gate |
| --- | --- |
| `inline_only` | Initial default after additive schema. Capable readers work; producers continue complete inline writes. No conversion or first referenced record yet. |
| `mixed` | ST05–ST10 and shared/global consumer qualification passed; every process/tool that can see format 2 is capable or demonstrably fenced. Bounded canary/conversion and capable referenced writes allowed. Small/no-eligible rows remain legitimate inline. |
| `normalized_required` | Same reader gate plus DB writer enforcement and operation/retry tests. Eligible heavy new writes must use the approved store. Unaware writers are rejected; inline-small is allowed, not an enforcement bypass. |
| `rollback_compatible` | Stop new referenced writes/conversions; capable binary keeps reading both formats while bounded reverse conversion runs. Existing data/pins remain. |

Mode transitions take the exclusive **try** control lock, compare expected revision and persist actor/receipt/new revision atomically. Concurrent producers hold its shared try-lock through commit, so a transition cannot straddle a write unnoticed. Unexpected downgrade/missing control fails closed. A real DB role/function/guard fence must reject obsolete writers; a shared unrestricted superuser credential is not proof of enforcement. ST03/ST10/ST14 must demonstrate the actual boundary before activation.

**The first referenced row is a global compatibility gate.** Repository listings, review, coverage, background jobs, catalog/chat caches, repair tools and administrative scripts may span sources/users. A geographic cohort is not an isolation boundary without a proven route/role separation. Inventory process and on-demand tool versions; drain/fence incompatible consumers before `mixed`. No partial rollout may expose templates to an old decoder.

Rollback first selects a storage-capable binary with normalized writes disabled. It does not select an unaware pre-storage binary. Retain all snapshots/blobs and migration/rollback pins; reverse through the lower-level codec with original byte/hash/token checks. Only after complete reverse receipts, zero reachable format-2 bindings, all relevant writers quiesced/fenced and independent reference/private/integrity qualification may an older binary even be considered. A referenced template being valid JSON is never evidence of backward compatibility.

## 9. Concrete acceptance fixtures and owners

These are specifications for future executable regression tests, **not tests passed in ST01**. Use synthetic source/institution IDs, never production writes or location-specific fixes. Keep all existing regression gates in the normalization plan.

| ID | Fixture / exact expected result | Owner |
| --- | --- | --- |
| F01 | Manifest `unicode-escaping`: CRLF formatting, literal `é`, escaped Unicode/slash/newline, 4096+ byte act token; reconstruct exact raw bytes and all four golden hashes. | ST02 |
| F02 | Manifest `two-slots`: Unicode before the first slot and two literals; offsets in final UTF-8 template differ from character/original offsets; all bytes match. Reverse SQL slot order still succeeds. | ST02/ST04 |
| F03 | A 4095-byte eligible literal stays inline; 4096-byte literal externalizes. Huge unknown `/notes` stays byte-exact inline. | ST02 |
| F04 | Real `$ref`, `snapshot_id`, `storage_format`, null values, and `/documents` object keys that look like array indexes do not become references. | ST02 |
| F05 | Duplicate keys, invalid UTF-8, lone surrogate, non-finite numeric token, depth 65, malicious manifest with 8193 slots/over-budget pointer or manifest: explicit unsupported/budget result; historical row unchanged. Exercise manifest limits directly; with the 4 KiB threshold, 8193 legitimate slots already exceed the 32 MiB input bound. | ST02/ST04/ST11 |
| F06 | Change key order/whitespace/escape spelling only: decoded values may agree; original/raw identities differ. Identical literals share only their blob. | ST02/ST04 |
| F07 | Two observations from independent sources share one blob; one source revoked or page rejected. Only authorized/current evidence remains visible; no inherited decision ID or grant. | ST06/ST07 |
| F08 | Two document URLs/digests in one observation; same bytes at independent sources; URL later changes bytes. Keep every original exact-reference tuple and original arrays/statuses/identity fields. Existing PG guards reject foreign identity mutations. | ST03/ST06/ST09 |
| F09 | Legacy inline with NULL hash hints; evaluated inline-small; valid referenced row: identical expected DTOs and existing semantic dedup/order. No normalization or extraction during GET. | ST05/ST07 |
| F10 | Delete/tamper privileged fixture's blob/root/slot/hash/offset; ordinary loader/store refuses corruption without overwriting or parsing projection as evidence. A concurrent legitimate binding switch returns changed, not false corruption. | ST04/ST07 |
| F11 | Before commit crash leaves no run/binding/content/outbox/receipt; after commit duplicate operation retry coalesces. New real check/source remains independent. | ST04/ST08/ST10 |
| F12 | Two PG sessions race same snapshot and different snapshots sharing a blob; losing try-lock aborts whole caller transaction, bounded retry coalesces bytes without duplicate event operations. | ST04/ST14 |
| F13 | Session A holds blob then needs discovery key; B holds discovery key then requests blob. B fails nonblocking and releases its complete transaction; no new deadlock or partial row. Repeat typed, derived, gazette and batch paths. | ST09/ST14 |
| F14 | Assess inline/reference then compact/rebind/update parent before publication: token loses; no stale current facts/chat. Lease/policy/revocation/removed evidence still blocks even with identical blobs. Reject all pages after success withholds old acceptance. | ST06/ST14 |
| F15 | Two backfill sessions or a direct inline update race: exact byte/generation CAS refuses stale input; fixed ceiling/cursor/retry budgets preserved, no NULL-match bypass. | ST06/ST12 |
| F16 | Apply additive schema twice to isolated current/legacy-shaped PG schemas; old IDs/private rows preserved, no synchronous history read, incomplete manifests/direct writes rejected at commit. | ST03 |
| F17 | `reassess` availability and coverage/reference/discovery SQL see identical eligible records before/after compaction, including whitespace-only text and rejected pages. Availability never implies acceptance. | ST05/ST06/ST09 |
| F18 | Global old reader/tool or unaware writer present: first referenced row/required-mode cutover denied. Crawler JSON cannot assert capability. Compatible small-inline writes remain valid. | ST10/ST14/ST21 |
| F19 | Switch write mode while a transaction holds shared control; transition fails nonblocking or waits only through an explicit bounded retry outside the transaction. No crossing stale policy/mode revision. | ST04/ST10/ST14 |
| F20 | Reverse conversion with pins restores original raw witness/hash/length and all IDs; incompatible old binary remains denied while any referenced binding remains. Orphan collection stays disabled. | ST13/ST19 |
| F21 | Multi-record batch crosses row/input/time limit: checkpoint completed bounded work; unresolved input unchanged; source copy/jobs/private data untouched. No reset of attempt budgets or whole-history startup scan. | ST11/ST12 |
| F22 | Historical witness 69659 and complete candidate's fresh ID/reference/private/sequence sets qualify on a new cold clone. P12 incomplete copy is refused; old physical-payload MD5 helper cannot certify a normalized template. | ST07/ST16–ST19 |
| F23 | A changed policy creates another immutable representation without invalidating supported old reads. Shared text changed only by escape spelling does not collide; malicious reused hash with unequal bytes fails closed without mocking the hash function. | ST02/ST04 |
| F24 | Repository 5000-candidate/500-result semantic selection matches old output without hydrating all bodies blindly; bounded query counts and measured peak memory/response behavior are recorded. No silent list truncation or undocumented DTO change. | ST05/ST15 |

## 10. Scope and alternatives

ST01 freezes this contract and golden vectors only. It does not claim PostgreSQL race/permissions proof, a migrated candidate, recovered normalized backup, deployed service, completed P12 or new browser controls. COLD-01 remains ST16's cold-clone integrity/data qualification gate. The historical schema-36 archive, incomplete P12 checkpoint and other drafts remain untouched.

Strongest simpler storage alternative: whole-payload deduplication plus LZ4. Rejected because only about 6.6% of sampled payload bytes were exact full-record duplicates; repeated heavy page strings also occur inside different records. Strongest locking alternative: a new blocking snapshot/blob hierarchy. Rejected because actual typed/derived callers acquire discovery locks on opposite sides of observation insertion; try-only storage acquisition preserves existing transaction ownership without adding a blocking edge or a separately committed staging subsystem.
