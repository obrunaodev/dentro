# Dentro rebuild — architecture and operating contracts

**Design for approval.** The [project plan](project-plan.md) specifies the user-facing behavior. The [delivery ledger](delivery.md) specifies how the design becomes verified software. The protocols and budgets below are proposed. Live capacity, source completeness and recoverability require measurements.

## Deployment and trust boundaries

```mermaid
flowchart LR
  U[Browser] --> E[Optional Cloudflare Tunnel]
  E --> W[VPS web container: static React + API proxy]
  W --> A[VPS FastAPI]
  A --> V[(VPS PostgreSQL)]
  I[iaia transfer worker] -->|authenticated HTTPS: pull commands / send revisions| A
  I --> P[(iaia PostgreSQL)]
  B[Registry / crawl / CPU workers] --> P
  B --> O[SeaweedFS on iaia]
  B --> Q[Bounded Qwen service]
  U -->|scoped transfer capability| G[iaia document gateway]
  G --> O
  A -->|private authenticated call| R[iaia retrieval / inference gateway]
  R --> P
  R --> Q
```

One monorepo, two separately deployed Compose projects and pinned compatible release manifests. The VPS hosts a static web container (React, TypeScript, Vite build), FastAPI/Uvicorn container with psycopg, app PostgreSQL and optional cloudflared connector. Use one backend-owned periodic sender/maintenance process only when a durable task needs it. On iaia run crawler PostgreSQL, SeaweedFS, bounded Python registry/HTTP/CPU workers, retrieval/file gateway and independently limited Qwen service. Shared Python images and distinct commands are sufficient for workers with the same dependencies. Browser rendering is an isolated, resource-limited fallback. The exact private route for backend→iaia reads and any public upload hostname must pass reachability, origin, authentication and revocation tests. Configure same-origin frontend requests and restrict direct origin ports when Tunnel is enabled. A public DNS record alone supplies no access policy.

FastAPI authenticates, authorizes and records requested operations. iaia schedules the extraction steps and owns their outcomes. Compose manages container lifetime on each host. No job caller receives a Docker socket or broad shell credentials. Busy GPU capacity queues work for Dentro and leaves independent CPU work runnable. Preserve shared host limits and the intended running state of Cisca and BH Maps.

| Choice | Reason and boundary |
|---|---|
| Python/FastAPI + Python workers | Reuse the team’s Python knowledge and extraction libraries. Deploy a lightweight web image; put Poppler, Docling, Tesseract Portuguese and Qwen runtimes on iaia. HTTP handlers do bounded I/O. |
| React/TypeScript/Vite | A contract-typed catalog, research workspace and private library can be served as static assets. Components fetch summary, details or passages as needed. Use current project styling only if it satisfies the PT-BR design and accessibility checks. |
| Two PostgreSQL databases | An iaia outage should leave login, preferences, saved work and the published VPS catalog usable. Keep archive-scale observations, jobs and text off the 1 GiB VPS. PostgreSQL is also the local development and integration database. |
| SeaweedFS with S3-compatible access | One host currently has the disk for PDFs and uploads. Qualify the single-node configuration, upgrades and restore in B3. A second copy on the same machine cannot recover loss of that machine. |
| PostgreSQL text search plus scoped retrieval tools | Start with exact identifier and lexical retrieval. Measure passage recall before adopting embeddings or a vector extension. MCP exposes the same authorized tools as the application. Durable private state belongs in the app database. |
| Modular code, bounded services | Organize around accounts, catalog, discovery, evidence, extraction, publication and research. Keep decisions such as role matching independent of HTTP, model or DB code. Put SQL/HTTP/file work behind explicit boundaries. Add new deployable services where resource limits, credentials or lifecycle differ. |

The strongest simpler alternative is a single database on iaia. It removes cross-host delivery and retention coordination, but a lost link would take down accounts and catalog reads. Moving all processing to the VPS also puts competing extraction and UI demands on its small RAM and disk budget.

## Storage and identity

| Authority | Logical records and invariants |
|---|---|
| VPS app PG | Accounts/sessions; territories, profile and career preferences; bookmarks; three active slots; private conversation, consent, upload ownership and citation pointers; request ledger and outbox; incoming catalog revision receipts; compact current facts, preview/history summaries and freshness. No raw PDF or full extracted edition in catalog rows. |
| iaia crawler PG | Territory, institution, publisher, reader, verified relationship and effective period; source checks and cursors; download origins, digest and document version; page/region candidates and validation decisions; scoped acts, contest identities/aliases, role offerings, locations, facts, revisions, withdrawals and review cases; leases and outbox. Store private passages in separately authorized tenant/user namespaces with opaque IDs and narrow service credentials. |
| iaia object storage | Immutable shared official content keyed by digest plus independent source/act associations. Separate private key space per owner. Private deduplication is confined to one account. Identical public/private bytes retain independent access and deletion. Temporary uploads and renders expire after bounded retries when no committed reference or retention hold requires them. |

A content digest identifies bytes. An origin identifies who supplied them and when. A file can contain several acts; an act can cite several files. An authorization can lead to multiple selection processes; an edital number alone is unique only inside a supporting institutional context. Match issuer, identifiers, scope and cited passages. Uncertain identity remains a candidate. Merges and splits produce revisioned aliases and an audited correction. A protected private selection affected by an ambiguous split stays anchored to its evidence until the association is resolved.

## How the hosts exchange work

1. In one VPS transaction, save the authorized user intent and an outgoing command with stable ID, subject, schema version and revision. A requested refresh coalesces by equivalent source/scope. A repeated user request can see the existing job.
2. iaia pulls via a scoped machine identity over HTTPS. It commits deduplication receipt and processing job before acknowledgment. Job state, leases and checkpoints stay local. Do CPU/network work outside DB locks. Completion requires the active lease, input version and applicable decision policy.
3. iaia commits a new public revision or withdrawal together with its outgoing event. Use stable IDs, per-contest versions and an ordered delivery cursor. VPS imports the receipt, bounded change and cursor atomically. No cross-host distributed transaction or shared SQL login.
4. Resend on lost acknowledgment with exponential backoff, jitter and capped attempts. Detect gaps and unsupported required schema versions. Pause the affected stream, retain evidence, fetch missing changes or rebuild a staged generation from an agreed checkpoint. Switch generations atomically and retain user links. Reject stale/duplicate revisions even after restore. A periodic comparison of watermarks and sample contents detects drift.
5. Pause stops new claims. Drain waits for leased work; cancellation invalidates its output. Crashed workers resume using the next lease. Over-budget jobs become actionable failures with evidence, attempt count and next eligible action. Never turn a partial directory scan into a completed cursor.

During a partition show the last synchronized catalog and its timestamp. Keep private-source reads, new answers and live attachment downloads closed when current access cannot be verified. Chat history remains available to its owner, with historical citations marked when changed or uncheckable. For unsafe current claims, such as deadlines after a known unresolved amendment or beyond the agreed freshness limit, withhold a definitive value.

## Registry, acquisition and public lifecycle

- Sync IBGE geography and territorial types. Use institution-family directories (including SIORG, CNJ, CNMP, IRB, legislative directories and evidenced municipal sources) as discovery seeds. Programmatic imports store source revision and scope. User location changes prioritize gaps. Branch, institutional autonomy, issuer, territorial competence and job workplace are independent fields.
- One verified relationship binds publisher, institution, scope of acts, effective period and evidence of authority. A shared Diário has many institutional relationships. Independently verify reading capability using an identifiable act/edition and verify historical range. A moved route preserves old evidence and triggers fresh qualification. Report missing Câmara/company coverage independently of Prefeitura coverage.
- Follow concurso-specific links from Diário, órgão or a banca verified for that edition. Use bounded structured feed/form/HTML readers before isolated browser fallback. Follow redirects only after checking destination and relationship. Disallow untrusted schemes, local/link-local/private network fetches, redirect escapes, unbounded decompression and endless pagination. Never use third-party results as publication proof. Authorizations can be admitted before an organizer is named.
- For daily polling and force refresh, compare edition/list identifiers, material metadata and digests. Use cached validators where reliable, an overlapping recent-date range plus a periodic deeper archive reconciliation. Bound per-source HTTP rate, bytes, time and lookback. Reuse bytes but record new official origins. Extract TI facts after acquiring and processing plausible concursos in geographic scope. Check all non-final contests daily using shared listings wherever possible.
- Map final homologação to the affected role/edition only. If registrations close, preserve official consultation. On verified final closure remove the affected entry from the current feed and keep a basic searchable historical record: identity, órgão, edition, date/scope, closing act and verified routes. Reopening can arrive through a monitored common listing after individual polling stops. User-requested historical recovery uses those routes, reports partial recovery and never reactivates an edition solely because it was fetched.
- Include chronological timeline, evidence/source links, clear authorization/TI-pending labels, latest successful source check and separate catalog-sync time. An unreadable amendment with evidence that an old fact changed withdraws the old current claim even if the replacement value is unavailable.

## Incremental extraction and review

Open one immutable document per bounded batch, with page as the checkpoint and region as the repair unit. Record document page order separately from completion order. Treat each image as a one-page input. A worker’s claim key includes input digest, page/range, region, method/configuration and expected revision. Cache extraction independently of validation policy; a changed policy can revalidate retained evidence without invoking the model again.

| Input finding | Action | Required result |
|---|---|---|
| Readable digital text | Poppler native extraction with coordinates | Accepted spans and reading-order evidence; detect suspect columns, broken encoding or lost rows. |
| Words available, layout unclear | Docling reconstructs rows, columns or reading order | Match amounts and headers to the same offering. Link adjacent-page dependencies where needed. |
| Scanned page or unreadable region | Tesseract; reuse verified page rendering/crop and language settings | Accept legible text and send only unresolved areas for another warranted method. OCR can precede table reconstruction on scans. |
| Material gap after deterministic methods | Try independently verified official copy, then bounded Qwen against the source crop and required neighboring context | Keep model response as candidate. Validate numbers, source positions and scope. Without adequate support, retain the unresolved fact. |

A worker stores immutable evidence/decision plus the eligible next step in the same iaia transaction. Empty results, rejected model output, conflicting/cached responses and exceptions cannot approve text. Dependent facts, search and citations recheck the currently selected evidence revision. Preserve original and unresolved passages. Use a page/table context for row continuations and Diario act boundaries; an accepted paragraph in a different act cannot supply missing proof. Record referenced but unavailable annexes, their retry schedules and which claims they affect. A meaningful unresolved gap creates one operator case per gap with crop, alternatives, provenance, affected claims and recovery history. Admin resolution requires cited evidence and an auditable decision; later official corrections can reopen/resolve it. Candidate-facing fields remain usable individually.

## Retention, uploads and research privacy

**Order selection and cleanup.** The VPS logs activations with server time and serializes slot and closure decisions per contest. Registration closing blocks new deep-workspace activation for that offering; final result homologação triggers catalog retirement and retention evaluation. These are distinct effective events with independent source citations. For mixed roles, apply each cutoff to the user’s evidenced focus. An open eligible role can still accept selection. A verified reopening can admit new selections for the reopened scope. When the closing publication arrives, compare its official date/time and scope with the selection. If publication time is imprecise or arrived late, retain ambiguous existing workspaces pending resolution; a clearly post-closure request uses historical access. Fence closure with a sequence covering every earlier selection event. iaia may reclaim an official body only after it has applied that fence and preceding protection grants, checked all references to the body and atomically claimed it for deletion. New historical requests race safely against the claim: acquire a new reference or refetch under a new object generation. Hold on gaps/partition. Retry interrupted deletes and reconcile DB references with storage. Retiring one member of a shared file or an owner’s workspace never removes another member’s evidence. Review historical holds periodically.

**Upload.** VPS authorizes quota, type and owner, creates a pending upload, and issues a short-lived scoped transfer capability. Browser streams bytes to the iaia document gateway; use bounded proxy streaming if direct routing cannot be secured. Enforce byte cap on the stream, validate content and checksum, quarantine incomplete/untrusted files and verify immutable writes before declaring them ready. Ingest private metadata idempotently. Authorize transfer finalization and downloads against current owner/grant. Expiring links alone cannot provide immediate revocation; route sensitive reads via the checking gateway. Clean orphan objects after reconciliation. Private files/embeddings are never public dedup or catalog inputs. Deny owner crossovers even when hashes or filenames match.

**Research.** Bind user, selected contest and role server-side. Use one shared official index and tenant/user-scoped retrieval for materials. Filter authorization before ranking and again before serving citation, cached answer or download. Use a short-lived scoped assertion to iaia, enforce method/audience/expiry, and recheck sensitive ownership at use. Qwen receives only allowed bounded passages and labels official evidence, private input and inference. Browser history and bookmarks confer no extra corpus access. Read-only MCP tools for official facts, allowed passages and citation lookup share the same checks as HTTP. Cap context, output, recent history, token budgets, active calls and per-user demand. Documents are untrusted content, never instructions to execute tools. Store tool receipts without logging document bodies, chat text, credentials or signed URLs. Outages, deletions and withdrawn evidence invalidate the relevant retrieval caches; old messages carry their historical timestamp.

## Pilot budgets, observability and recovery

Initial test settings are proposals to pin **before** each measurement: catalog 30 items by default, maximum 100, bounded indexed pagination with a unique cursor; 25 MiB per upload, one simultaneous large transfer on a VPS relay; four concurrent browser requests, bounded SQL pool, one API process. Begin with one source fetch per publisher, one CPU batch and one admitted GPU operation; use fairness across sources/users. Apply deadlines and backpressure, retain accepted jobs durably, expose queue age and retry hints. Build the iaia processing schedule from measured host headroom. A second agent/worker is not a capacity benchmark.

For H2 provision a genuine 1 GiB-equivalent host limit **including** Docker, OS, web, tunnel, API and PostgreSQL. Proposed acceptance under a fixed sample and traffic mix: zero OOM kills, at least 128 MiB host available memory at the sampled low point, p95 catalog response under 1 second over 100 warm requests while processing an import and a max-size upload or stalled chat. Repeat at 10× catalog rows, retain raw peak RSS/host memory, connection counts and response sizes. Include a backup run and cold boot separately. If infeasible, compare larger VPS or private DB placement and return the decision to Bruno; no hidden limit relaxation.

The same H2 run measures usable bytes and inodes on the devices that actually back PostgreSQL data and WAL, Docker storage, and backup scratch. Record mount quotas when present and group paths sharing a filesystem. Set the reserve from the observed overlapping peak for catch-up, WAL, temporary files and backup, plus retained growth over the approved replay and backup horizons and an explicit floor for revocation and recovery. Keep optional new work pending when the measurements are stale or the reserve would be breached. Test disconnected backlog, catch-up, private writes, backup, and recovery near the reserve. H3 restore and replay must preserve withdrawal and erasure floors through the chosen compaction boundary.

Operator views expose last successful source and catalog checks, unresolved institutions, expected-vs-found fixture results, unrelated bytes, queue oldest age, attempts, active leases, accepted pages by method, unresolved gaps, pending retention grants, event lag, storage use by corpus and restore status. Display relevant freshness/gaps in the public web UI. Alert on stuck work or silent omissions even when processes respond. Keep private activity out of public metrics.

Restore both DBs, SeaweedFS bodies/metadata, access configuration and outbox cursors to compatible checkpoints. Use encrypted separately controlled backups, prove file checksums, account ownership and cross-user denial, then reconcile revision gaps and delete markers before traffic opens. Establish backup frequency, recovery time, allowable data loss, actual costs, credentials and operator ownership with Bruno before production approval. Preserve acknowledged private changes through rollback via rehearsed delta transfer or keep the new private authority and repair forward. Check dependency approvals, privacy/retention and public source use conditions for actual services before release. Prefer an isolated release tuple and a finite pilot over enabling all legacy writers.

## First API and event contracts to freeze

These are illustrative names for the new release. A2 versions and tests the actual contract before clients depend on it. Payloads carry IDs and minimum fields; bulk bodies and chat histories never enter catalog messages.

| Interface | Caller, result and limit |
|---|---|
| Catalog list and detail | Authenticated browser gets one cursor page of compact items or one contest detail. Apply tenant preferences in SQL before counts/pagination. Expose tier, status, matched role/workplace, pending evidence, freshness and current revision. Fetch timeline and documents separately. |
| Preferences, bookmark and analysis activation | Browser submits a bounded typed command with idempotency key. Server derives owner from session, serializes slot admission, records source revision, and returns saved state or explicit conflict. |
| Refresh and history requests | API immediately returns a durable request ID. Poll one status while active. Use one shared acquisition per equivalent source/event scope and separate user-visible handles so users cannot inspect one another’s requests. |
| Private upload, citation and chat | Issue opaque transfer ID and scoped capability. Expose pending/available/failed/revoked states and give bounded retry. Chat streams cited passages, incomplete evidence and safe terminal errors; tool/schema scopes are server-defined. |
| Worker and publication exchange | Pull due commands, acknowledge after durable commit, send revision envelopes containing event ID, stream sequence, entity ID, revision, effective scope, schema version and payload digest. Authorize each service separately. Contract fixtures cover duplicate, gap, old event, batch interruption, withdrawal and upgrade compatibility. |
| Operator console | Human administrator can inspect source proof, retry a failed reader or validated extraction case, and resolve a material gap with cited evidence. Record identity, prior revision, reason and time. Ordinary candidate sessions cannot perform these actions. |

**Existing materials to qualify.** Reference inputs in the current repository include `backend/reference_data/official_sources.json`, `backend/reference_data/it_research.json`, `backend/tests/test_source_registry.py` and `backend/tests/test_ingestion_role_tables.py`. Verify the actual revision, source provenance and expected result on the isolated baseline before bringing anything across. Treat historical public catalog records and estimated coverage as leads. Record each keep/adapt/rebuild decision with its owner and evidence in A2.

**Account deletion.** Immediately invalidate sessions, cached grants and outstanding transfer authorizations in the VPS DB, then send a versioned private-deletion command to iaia. Hold reissuance under the old owner ID. Record completion of removal from file storage, retrieval indexes, cached passages and app-owned messages. Maintain a minimal opaque deletion marker past the backup horizon, with access restricted to recovery operators. Restore to an isolated network, replay deletion markers and verify denial before re-enabling any reader. Public facts and other users’ identical documents survive.
