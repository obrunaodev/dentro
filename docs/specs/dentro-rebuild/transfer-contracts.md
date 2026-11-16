# Dentro rebuild — A2.2 transfer contracts v1.0.0

**Design and isolated evaluation only · 2026-11-16.** This freezes proposed durable control-plane JSON envelopes and a stdlib reference validator/state machine. It does not implement HTTP routes, authentication, PostgreSQL transactions, object storage, two-host delivery, a browser interface or production deletion. [Ownership](data-ownership.md) remains authoritative for domain decisions; [architecture](architecture.md) and [delivery](delivery.md) define later runtime gates. A2.3 still owns selection/closure/retention examples.

## Roles, identities and bounds

VPS alone authorizes user intent, ownership, grants, revocation and deletion; iaia alone decides processing outcomes and public revisions. `subject` identifies the sending **service**, never an authenticated person. `owner_id` is an opaque, never reused account identifier assigned by VPS. Receiving a body claiming either identity proves nothing.

The receiving HTTPS boundary must verify the credential cryptographically using its configured issuer/key policy and derive a trusted service context independently of request JSON. Pin audience, logical operation (`deliver` or `ack`), stream and permitted message kinds; enforce current credential epoch and `issued_at <= now < expires_at`, at most 300 seconds lifetime. No clock-skew allowance in v1. Credential revocation takes effect at use; a token's cached signature/expiry alone is insufficient. B1/B2 must select and test the credential mechanism, route bindings and current epoch source; these are proposed logical operations, **not deployed URL names**. Do not accept the evaluator's context dictionary from a client.

A machine credential does not grant a person access. Before issuing a private command VPS checks the current authenticated owner, quota and permission. At private read, upload finalization, job result commit, retrieval/citation/cache serving and download, the iaia gateway must obtain a current owner/object/generation/method authorization from VPS and recheck it at commit/use. If VPS or the link is unavailable, deny those actions. Public processing can continue; previously synchronized public catalog and VPS-owned history remain readable subject to freshness policy.

| Name | Exact v1 type/bound |
|---|---|
| `ID` | ASCII string, 1–96 characters, `[a-zA-Z0-9][a-zA-Z0-9_.:-]*`; opaque, no paths/URLs |
| `UUID` | Lowercase canonical UUIDv4 string, 36 characters |
| `REV` | JSON integer 1–9,007,199,254,740,991; booleans/floats rejected |
| `DIGEST` | 64 lowercase hexadecimal characters |
| Time | UTC Unix seconds, integer 0–9,007,199,254,740,991 |
| Public fact value | 1–512 Unicode characters excluding U+0000–001F/U+007F and unpaired/surrogate code points; PT-BR supported |
| JSON | One UTF-8 object, both raw wire and canonical encoding maximum 65,536 bytes; exact keys; no duplicate keys, nulls, nonfinite numbers or unknown variants |

No implicit defaults, optional extra fields or unknown-field pass-through. Enforce request limits before decoding, and a decoded/decompressed limit if compression is ever enabled; v1 proposes identity encoding only. Object bytes use a separate bounded stream (25 MiB), never JSON/base64. UUID uniqueness is an originating authority responsibility, backed by unique constraints in the future database.

## Durable envelopes and digest definition

Every message has exactly these fields:

```json
{
  "schema_version": "1.0.0",
  "message_id": "00000000-0000-4000-8000-000000000001",
  "kind": "refresh",
  "subject": "vps-transfer",
  "audience": "iaia-transfer",
  "stream": "vps-commands",
  "sequence": 1,
  "payload_digest": "<64 lowercase hex characters; see fixtures>",
  "payload": {"request_id": "00000000-0000-4000-8000-000000000001", "scope_id": "mg-state"}
}
```

The digest placeholder above is explanatory; complete executable payload examples are in the [synthetic fixtures](../../verification/dentro-rebuild/contracts/fixtures.json), and tests construct their complete envelopes. A message ID binds the **whole immutable envelope**, including schema, route, sequence and payload digest, not just its payload.

**Dentro canonical JSON v1** is precisely Python stdlib `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")` over schema-validated values. Object key order is sorted; array order is significant; no Unicode normalization occurs. `/` is not escaped; Unicode characters use lowercase `\u` escapes and supplementary characters use surrogate pairs, as produced by that encoder. No floats are allowed. `payload_digest` is SHA-256 of those canonical payload bytes. The receipt's `envelope_digest` is SHA-256 of the canonical entire envelope including `payload_digest`. These are integrity/identity checks, not signatures. `content_digest`/`document_digest` instead hash the **original raw file bytes** without transformation. The fixture includes the canonical `{"a":1,"b":"S\u00e3o"}` test vector.

Use one persistent ordered lane per direction in this pilot: `vps-commands` (`vps-transfer` → `iaia-transfer`) and `iaia-events` (reverse). Each starts at sequence 1; never reset or reuse sequence numbers after restart, restore, key rotation or release. This intentionally trades concurrency for a small ordering contract. A future per-owner/contest lane needs a new negotiated contract and migration, not an undocumented stream name. A deletion/revocation must not depend on ordered delivery for immediate access denial: VPS revokes locally first and iaia checks live authority at use.

## Exact payload register

The [executable schema](../../verification/dentro-rebuild/contracts/transfer_contract.py) defines exact keys and the [fixtures](../../verification/dentro-rebuild/contracts/fixtures.json) provide one synthetic payload per family. `OWNER` means exactly `{owner_id: ID, authorization_revision: REV}`. `OBJECT` means OWNER plus `{object_id: ID, generation: REV, content_digest: DIGEST, byte_count: integer 1–26,214,400}`. These abbreviations expand fields; they are not nested JSON objects.

| Kind / authority | Exact payload fields beyond expanded groups | Meaning and receiving effect |
|---|---|---|
| `refresh` / VPS | `request_id: UUID`, `scope_id: ID` | Authorized/coalesced shared source scope; receipt and local job commit together. No account profile or document body. |
| `private_ingest` / VPS | OBJECT, `request_id: UUID` | Authorizes a bounded quarantined object generation for this owner; creates one local job. Never authorizes a public import. |
| `owner_revoke` / VPS | OWNER | Higher owner authorization revision invalidates older grants, capabilities and pending results. Does not itself prove physical deletion. |
| `owner_erase` / VPS | OWNER, `deletion_revision: REV` | Permanent owner tombstone and resumable erasure intent. Command acceptance is **not erasure completion**. |
| `protection_grant` / VPS | OWNER, `grant_id: ID`, `evidence_id: ID`, `grant_revision: REV`, `selection_sequence: REV` | Opaque retention reference, no notes/bookmark list. Stored by owner/grant; cannot grant private content access. |
| `protection_revoke` / VPS | OWNER, `grant_id: ID`, `grant_revision: REV` | Higher grant revision removes that retention reference; retains its revision floor. |
| `selection_fence` / VPS | `contest_id: ID`, `through_selection_sequence: REV` | Records an ordered completeness boundary only. A2.3 must define the selection proof and safe reclamation decision; this message alone never deletes official evidence. |
| `catalog_revision` / iaia | `contest_id: ID`, `revision: REV`, `state: current\|withdrawn`, `reason: verified\|amendment_unresolved\|correction\|retired`, `source_checked_at: Time`, `facts: list[0..32]`, `evidence: list[1..32]` | Atomic replacement of one contest's compact reference projection. Each fact is exactly `{fact_id: ID, value: public fact value, evidence_id: ID}`; each evidence pointer is exactly `{evidence_id: ID, document_digest: DIGEST, page: integer 1..100000}`. IDs unique within their list; each fact points to listed evidence. Withdrawn requires empty facts; preserves cited withdrawal evidence. |
| `private_ready` / iaia | OBJECT, `command_id: UUID` | Completion metadata must match the authorized ingest's owner, object, generation, authorization revision, digest and size. VPS accepts only against its saved intent and current authorization; a stale completion is delivered-but-denied. |
| `private_erased` / iaia | OWNER, `deletion_revision: REV`, `command_id: UUID`, `erased_stores: list[6]` | Authenticated completion for the canonical deletion command. List contains each of `bytes`, `passages`, `indexes`, `caches`, `temporary`, `jobs` exactly once. Exact owner/auth/deletion/command match required. |
| `command_status` / iaia | `command_id: UUID`, `state: queued\|running\|failed\|complete`, `reason: none\|budget\|source_unavailable\|revoked` | Bounded status for a known VPS outgoing command; stored separately from authorization. `complete` cannot make an upload ready, prove erasure or grant access. |

**Catalog scope limit.** This v1 reference projection freezes delivery/withdrawal semantics, not E3's complete domain or browser API. `fact_id` must be stable and scope-qualified by the producing domain; a partial correction replaces the full compact snapshot while retaining unaffected facts. An event-level withdrawal withdraws the entire reference projection, so it cannot represent a partial role withdrawal by deleting the whole contest. E1/E3 must freeze explicit offering/act/effective-scope and alias/merge/split fields and a compatible next payload version **before using this transfer for real catalog publication**. Registry label replication likewise needs its bounded schema before C1/F2 consumes it. Do not pack domain JSON, text, dates-with-unknown-scope or invented delimiter conventions into `value` to evade that gate.

No password/session digests, cookies, tokens, signed URLs, chat/profile/notes, filenames, raw PDF text, crops, embeddings or private evidence passages belong in these durable envelopes. Only trusted classified public facts may enter `catalog_revision`; a schema cannot prove that a string was sourced publicly. iaia publication must independently check provenance and reject private-derived input. Private and public copies of identical bytes have independent namespaces, permissions and erasure.

## Acknowledgment and atomic state transitions

An ACK has exactly `schema_version: "1.0.0"`, `receipt_id: UUID`, `message_id: UUID`, `receiver: vps-transfer|iaia-transfer`, `stream: vps-commands|iaia-events`, `sequence: REV`, `envelope_digest: DIGEST`, `durable_commit_id: UUID`, `disposition: applied|stale|denied`. It is produced by the receiving service, not the sender. `durable_commit_id` identifies the receiver's application transaction/receipt, not an invented PostgreSQL transaction ID. Lost responses return the **same saved ACK** on replay. ACK is transport acceptance, never proof a job finished or data was physically erased.

1. Sender commits domain intent/outbox together; sequence allocation and outbox insertion must be atomic. Failed transactions must not leave unfillable sequence holes. Retry the identical stored envelope, with bounded backoff/jitter. Do not regenerate IDs or change schema on retry.
2. Receiver validates bytes, exact schema/digest, authenticated service permission and route **before** checking duplicate receipts. Revoked credentials cannot retrieve old ACKs. It commits incoming receipt, effect/job and cursor together; only then emits ACK. Failure before commit produces no ACK and no durable effect.
3. Same `message_id` + same full-envelope digest returns saved ACK without work. Reuse with a changed kind/payload/sequence/version/route is a conflict: no receipt, cursor advance or domain change. A different ID at an already occupied sequence is also a conflict. Retain receipt identity/floors across supported replay/backup horizons; do not silently age them out and accept unknown old traffic.
4. `sequence > cursor+1` is a gap: no receipt/effect/cursor advance; pause that lane and its unsafe current claims, request missing records, and keep private reads fail closed. The reference model exposes a nondurable `blocked_through` latch, separate from unchanged durable state. Resume only after every missing sequence through the observed gap is committed. Do not skip or ACK ahead. Unknown old sequences are conflicts, not successful duplicates.
5. Entity revision is independent of event identity. For each contest, next revision is exactly current+1; new event ID with an identical older revision is receipted `stale`. Reusing an existing entity revision with changed payload is a conflict even with a new event ID. Withdrawal advances the same revision floor; old revisions cannot resurrect its facts. A higher current revision can reopen only on a new validated official decision. Known amendment uncertainty suppresses affected claims while the replacement is unresolved.
6. Sender verifies authenticated ACK service, method, audience, stream, exact message ID/sequence/envelope digest and supported version, then transactionally retires only that outbox record. A bare HTTP success, arbitrary cursor, unbound ACK or `durable_commit_id` string is insufficient. ACKs are individual, not cumulative acknowledgments of unseen messages.

`request_id` also binds kind + payload across re-enveloped commands; conflicting reuse is rejected and an identical logical request creates no second job. `(owner_id, object_id, generation)` binds immutable ingest metadata; a different request cannot reset a ready generation or replace its bytes. A legitimate new version uses a new generation and separately authorized intent. Grant revisions retain inactive tombstones; equal revision with different grant content is a conflict and older grants cannot revive revoked references.

## Erasure, partition and restore

VPS revokes sessions/account use and capabilities, advances owner authorization, records a never-reused opaque deletion marker and canonical erase command in one local transaction. It removes its private messages, profile, preferences, links and notes according to F5's implementation while retaining only restricted minimal reconciliation metadata. The reference model has no such application tables and does not claim to erase them.

While iaia is disconnected, the VPS deletion remains **pending remote erasure**; current private reads, finalizations and commits are denied because a fresh authorization cannot be obtained. Do not label queued erasure complete. Once delivered, iaia stores the tombstone before cleanup, cancels/fences jobs, and erases each owner's originals, passages, indexes (including embeddings if introduced), cached answers, temporary uploads/renders and processing artifacts. Physical operations are retryable. Failures preserve pending state. Identical content owned by another user and independently public evidence survive.

Late `private_ingest`, `private_ready`, grant and cached-token work for a deleted owner is delivered `denied` without materialization; future owner IDs must never reuse that identity. Repeating the same logical deletion under a new message ID keeps the **original canonical command ID**, returns `stale`, and cannot change deletion/auth revision. `owner_revoke` cannot weaken or alter an existing deletion marker. Only after **every** store is empty does iaia commit an outgoing `private_erased` with the canonical command ID. VPS matches it to its own deletion intent before marking remote erasure complete. A valid ordinary ACK never does this.

Backups are recovery-only, not serving replicas; erasure from active stores does not mean historical encrypted backups have already expired. Keep restricted deletion markers beyond the approved backup horizon; production backup expiry/horizon and recovery operators remain Bruno's policy decisions. Do not retain private message bodies or full original envelopes just to prove deletion.

On restore, disable serving, claims, new upload authorization and incoming delivery first. Local revocation remains permitted as a safety control. Obtain the latest authenticated deletion-marker checkpoint and catalog/receipt/cursor watermarks from the surviving authority or independently controlled recovery journal; verify it is complete and not rolled back. Apply deletion markers and deny deleted owners **before** enabling any traffic, resume cleanup, and reconcile pending erasure receipts. If the authoritative checkpoint is unavailable, remain closed. The reference `restore(snapshot, required_marker_digest)` takes a **trusted externally pinned latest complete marker-set digest**; it cannot discover completeness or freshness. `reconcile_deletions` requires exactly that marker set. It demonstrates private tombstone replay, not distributed checkpoint discovery or backup deletion.

Public restore additionally requires retained withdrawal/revision floors and receipt history. If a backup predates acknowledged messages, reconcile the missing range before serving; never trust its lower cursor as permission to replay stale work. For irretrievable gaps, stage a complete replacement generation from an agreed compatible checkpoint, validate identities/aliases, withdrawal floors, private pointers, content digests and watermarks, then switch atomically. A failed staging run leaves the old generation unavailable for unsafe claims and unswitched; no partial import. **Staged public rebuild, authoritative checkpoint acquisition, actual SQL crash durability and multi-host restore remain B2/H3 tests; the Python model does not implement them.**

## Transient transfer register and consumer gates

The durable envelope never carries private inference or binary streams. These are the minimum separately versioned v1 logical request contracts; unknown fields are rejected and all IDs use the types above. They are normative design, **not implemented by this evaluator**. Each named consumer must publish its exact serialized schema, route/method binding, response/error variants and executable boundary tests before integration; no consumer may infer a production route from these names.

| Proposed operation / consumer | Required request/assertion and bounds | Response/authorization gate |
|---|---|---|
| Upload capability / B3, F4 | VPS-issued verified assertion: `schema_version`, `capability_id: UUID`, `owner_id`, `object_id`, `generation`, `authorization_revision`, `audience` pinned gateway ID, `method: upload`, `max_bytes: 1..26214400`, `issued_at`, `expires_at` (≤300s), `credential_epoch`; optional checksum is not allowed in this minimal form—final digest mandatory at completion | Stream ≤max bytes; quarantine, validate type/content and raw-byte digest; current owner/generation authorization at finalization; ready metadata must match immutable ingest intent. No direct object-store credential. |
| Read/citation capability / F4, G1 | Same assertion identity/time fields, `method: download|citation`, owner/object/generation/auth revision, `passage_ids: list[0..32] of ID` (empty for whole-file download) | Current authorization at use, owner-scoped storage lookup and range/byte bounds; never use knowing a digest or a historical citation as permission. No bypass via a long-lived signed URL. |
| Retrieval / G1 | Authenticated service + owner/auth revision, `request_id: UUID`, `contest_id`, `role_id`, `query: Unicode string 1..4000`, `private_object_refs: list[0..16] of {object_id, generation}`, `limit: integer 1..20` | Filter before ranking and again before serving; ≤20 results, each opaque passage/evidence ID, source class `official|private`, generation/revision, ≤2000 text characters; ≤65536 response bytes. No other owner's candidates. |
| Inference / G1, G2 | Same bound owner/contest/role scope, `request_id`, `question: 1..4000 chars`, `history: list[0..8] of {role: user|assistant, text: 1..2000 chars}`, `passage_refs: list[0..20] of ID`, `profile: Unicode string 0..2000 chars` only with current consent, `max_output_tokens: integer 1..2048` | Resolve refs through authorized retrieval; total serialized request ≤65536 bytes; bounded streaming output ≤32768 bytes with timeout/cancel; citations carry evidence revision, no fresh grant. Qwen sees bounded authorized text only, never instructions granting tool rights. |

The consumer gate must pin exact Unicode/control-character policy, capability signature format/revocation lookup, allowed MIME/file structure, retrieval effective scopes, assertion response/failure shape, stream framing and lease/commit authorization fencing. These missing runtime bindings are explicit gates, not a claim those paths already work. The normative budgets can change only through a reviewed version change before the consumer is accepted.

## Compatibility and evaluation receipt

`1.0.0` is an exact allowlist, not a promise to accept every `1.x` payload. Unknown version, kind, required field or field value is rejected without ACK/effect/cursor advance; pause the lane at that record and expose a sanitized operator error. Negotiate sender/receiver supported versions **before** switching producer output; retain an old decoder/outbox bytes until its lane drains or use a reviewed checkpoint migration. Never rewrite an existing message ID during upgrade. A new schema, higher limit or domain field requires new fixtures and compatibility review. Separate app releases may coexist only with a pinned compatible transfer manifest.

Run from repository root:

```sh
python3 -m unittest discover -s docs/verification/dentro-rebuild/contracts -p 'test_*.py' -v
```

The evaluator is stdlib-only and imports no application code. Tests use two independent in-memory receiver states, metadata-only simulated stores, deterministic synthetic envelopes and injected precommit failure. They cover exact schema/digests, trusted identity/expiry/credential revocation, sender ACK binding, duplicate/conflicting IDs, sequence and entity revision gaps, stable job/object identity, stale withdrawal, owner-specific erasure, late work/results during partition, incomplete cleanup receipts, canonical delete retry and restored tombstone replay. The CLI validates one envelope file; it does **not** authenticate the sender or execute a job. Tests exercise both CLI success/failure through a temporary envelope file.

Executable evidence proves behavior of this reference model only. Python assignment/deepcopy is an isolated atomic-transition illustration, not proof of PostgreSQL rollback/crash recovery or atomic storage deletion; current authorization contexts and recovery checkpoint freshness are supplied by the test. No host, database, network, GPU, deployed service or actual document bytes were touched. Production acceptance remains B1/B2/B3, E3, F4/F5, G1/G2 and H3, with A2.3 governing selection/cleanup semantics.

**Alternative considered:** a generic extensible envelope with arbitrary payload JSON would reduce schema maintenance, but permits unbounded/private data replication and ambiguous compatibility. Exact bounded family schemas with an explicit consumer version gate provide a reviewable boundary; the flat catalog fixture stays deliberately limited until the E3 domain contract is approved.
