# ST00 — Observation storage baseline and reference matrix

**ST00 complete: inventory and cold identity inspection only. No implementation, migration, COPY, database startup, live SQL or deployment.** Baseline commit `4cd0b24`; started 14 November 2026 at 19:04:14 BRT, with a 19:34:14 deadline.

The companion JSON is the line-level index: **117 boundaries in 47 Python source files / 434 matched lines**, plus 13 indirect/preprocessing/API consumers and explicit admin-route notes. A second sweep covered **471 tracked production code/config files**, including shell/SQL/frontend sources, with no additional unmapped observation/reference files matching the search terms. Tests/docs are excluded from the production census. File hashes bind the inventory to this checkout; this is a source-level census, not a query of live database catalogs or a proof about unknown dynamically generated external code.

Every indexed boundary has one owner from ST05–ST10 or is an explicitly preserved offline artifact. Multiple lines belonging to one function are grouped, not silently dropped. Markers/JSON literals in the machine index aid searching; the semantic requirements below govern the work.

## 1. Baselines must not be mixed

| Baseline | Verified status and meaning |
| --- | --- |
| Current application source | `4cd0b24`, clean at entry; highest allocated source schema marker **60**. Markers 57/58/59/60 belong to exact document references, retirement selections, continuity obligations and atomic retirement. No new number reserved. Historical marker 47 has two different source descriptions; recorded, not repaired. |
| Original logical archive | Schema **36**, 133 tables; immutable archive size 15,794,135,206 bytes and recorded mtime match. Original SHA is in P11; the whole file was not rehashed in ST00. The earlier full decode established 100.2 GB for the observations SQL/text stream. |
| Complete-copy candidate | Historical V12 upgrade receipt says schema **56**. Its directory and stopped container are available; fresh cold control identity was verified in ST00. Application schema/counts/IDs were **not** freshly queried. |
| Incomplete P12 target | Separate cluster, still **132 tables / 179 post-data objects**, `complete=false`; checkpoint hash unchanged. Not a complete migration source. |
| Future normalized candidate | Does not exist from this card. It needs the ST16 cold-clone qualification and a newly captured actual data/private/reference baseline. Never deploy an old rehearsal copy over newer live writes. |

Schema-marker maxima are not interchangeable with a full schema contract. `postgres.py:schema_contract` fingerprints all schema scripts, and `application_schema_state` governs constructor DDL skipping. ST03 must update the actual registration/fingerprint path without running a startup history backfill. SQLite schema definitions remaining in `legacy_sqlite.py` are historical artifacts: `PostgresRepository` inherits `Repository`, not that class, and `open_repository` requires PostgreSQL. They do not authorize a fallback.

## 2. Exact available cold source; ST16 still owns data qualification

- Directory: `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working`.
- Owning database container: `/dentro-v12-fresh-20261113-postgres`, **exited 0**, PID 0. Its matching bind is `/var/lib/postgresql/data`.
- Immutable image: `sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d` (the previously verified PostgreSQL 16.14 image).
- Read-only `pg_controldata`: PostgreSQL major 16, control version 1300, catalog version 202307071; cluster **shut down**, checksums version 1; system identifier **7703332848834527266**.
- Last shutdown/control modification: **13 November 2026 17:57:26 UTC**. Latest checkpoint: `52/A0B20568`, REDO WAL `0000000100000052000000A0`.
- `global/pg_control` SHA-256: `f3485d999ee3b3eaccac84f065f7139f9fd891591c6efdaa25fedad5a4ccc5d0`.

The last source-container startup/shutdown is **later** than the V12 checksum-after container's 16:52:55 UTC completion. That is a real chronology difference, not proof of changed application rows or corruption. The cold identity matches the historical cluster; it does not freshly certify all rows, roles, indexes, private values or sequences.

**Downstream gate COLD-01, owned by ST16:** prove the source remains stopped/clean at clone time; capture source/image/control identity and a complete clone manifest; qualify the new clone's actual integrity, schema, counts, ID/reference sets, private state and sequences before migration. Reuse prior checks only when their identity/scope still matches. If unexplained drift is found, block ST17 and create a bounded acquisition/requalification repair. ST00 is not blocked from finishing its source/contract inventory by deliberately deferred SQL checks.

Only a new one-shot read-only metadata utility was executed. The database itself was not started, copied, mounted writable or queried. No authentication nonce or raw credential is included in the sanitized receipt. Before/after external container state/configuration hashes matched.

## 3. Data/identifier baseline retained for future comparison

Historical archive facts, not new cold/live counts:

| Entity | Schema-36 count / preservation requirement |
| --- | --- |
| `source_observations` | 4,314,966; retain each original `id`, `run_id` and source relationship. No observation ID remap or historical row merge. |
| `source_runs` | 376,370; retain IDs, source IDs, original check clocks, modes and reclassification markers. |
| `worker_jobs` | 4,536,389; queued/running/dead state is inert copy data, not authority to execute it. Keep keys, input references, leases/attempt budgets and generations. |
| `opportunities` | 28; preserve IDs, aliases, observation evidence and user links independently of storage layout. |
| `document_page_versions` | 96,813; preserve canonical extraction/validation cache identities and content. This is not the table being compacted. |
| `source_document_versions` | 16,384; preserve latest-URL semantics and historical exact-reference ledgers separately. |
| Original account cohort | User ID **1**; seven protected fingerprint groups below. Later candidate fixture/newer users must also be captured, not erased to match this older cohort. |

Original observation witness: ID **69659**, raw payload UTF-8 length **1,107,474**, MD5 **`34889b29b70241970564dda0ffa07710`**. After normalization this witness must compare reconstructed original bytes, not the compact physical `payload` column. No fresh witness read was run here.

The original five identity sequences are `opportunity_versions_id_seq`, `source_document_changes_id_seq`, `source_observations_id_seq`, `source_runs_id_seq`, `users_id_seq`; original archive SET items are 4703–4707 for this archive only. P12 has not verified those restored values. ST16 must capture the **complete candidate's current** sequence values/`is_called`, including newer fixture/current rows. Do not replay older sequence literals over newer data.

### Private fingerprint protocols

Both historical protocols are preserved; their different hash values do not themselves mean data changed:

1. Schema-36 `inspect_copy.py` selects original users, then `users.id` and each `user_id`/`owner_id` group in deterministic `row_to_json(t)::text` order. Hash each row as compact sorted-key, non-ASCII-escaped UTF-8 JSON followed by byte **`0a`**. Empty group hashes empty bytes. The actual delimiter was checked from the script AST, not inferred from displayed escaping.
2. V12 application's `_private_snapshot` uses its recorded original cohort `[1]`, expected column projection per group, the same SQL row order, then hashes a **complete sorted-key JSON array with default separators**. Empty group hashes `[]`. Its column lists/hash values are in the companion JSON.

Seven schema-36 protected groups: `users.id` (1 row), `collection_refresh_requests.user_id` (204), `documents.user_id` (0), `saved.user_id` (0), `sessions.user_id` (83), `user_collection_sources.user_id` (1), `user_region_preferences.user_id` (1). Only counts/hashes/column names are retained; no profile, password hash, session token or document contents are emitted.

Capture fresh all-user/current-copy ownership before migration; preserving the historical cohort is necessary but not sufficient for protecting users/fixtures created later. Existing `document_page_versions` cache hashes remain a separate protocol and must not be rewritten merely to agree with the new observation storage layout.

## 4. Reference graph: preserve values and identity, not only counts

| Reference surface | Actual binding / constraint and treatment | Owner |
| --- | --- | --- |
| Observation parent | `source_observations.run_id -> source_runs.id` FK; source resolved through the run. IDs remain unchanged. | ST08 |
| Catalog evidence | `opportunity_evidence.observation_id -> source_observations.id` FK; preserve notice/hash/source-specific relationship fields. | ST06 |
| Exact document origins | `source_document_references(digest,observation_id,document_url)` PK plus `source_id`; PG FK/immutable/source-identity guards added by current schema 57. Keep all four tuple values, including same bytes at different URLs/sources. | ST06 |
| Workspace publication | `workspace_publications.observation_id` has **no declared observation FK** in source; workspace/url/source composite identity and publication clock must survive. | ST09 |
| Discovery record revision | `discovery_record_observations(...,observation_id)` has no observation FK; its declared FK is to `discovery_record_versions`. Preserve source/key/revision/observation tuples and semantic binding checks. | ST09 |
| Linked fetch origin | `linked_resource_origins.observation_id` has no observation FK. `origin_key` hashes resource key, source, publication URL, parent URL and notice metadata—not the observation ID. Preserve institution, notice identifiers, diary act URL, URL/query semantics and the existing key. | ST06 |
| Scan/reassessment cursor | `extraction_scan.observation_id` is an operational high-water mark, not a normal source FK. Exact reassessment cursor includes digest, upper observation ID, after ID and after URL. No renumbering/reset. | ST06 |
| Jobs and stable job keys | Job JSON carries observation ID or `origin_key`; publication/document-scan job keys embed IDs. Other jobs resolve source/run through origins. These are executable references despite lacking DB FKs. | ST10 |
| Reclassification lineage | `source_runs.result.reclassified_observation_id`, original run ID, archive key, extraction policy/evidence revision and target version are historical/operation references. Preserve dedup keys and original clock semantics. | ST08/ST10 |
| Migration/retirement receipts | Existing ledger resource keys/counts/cursors, origin/destination proofs and selection/continuity/retirement JSON retain source/observation ownership indirectly. Do not reuse a document-reference migration namespace for storage conversion. | ST06 |
| Opportunity DTO/history | `opportunities.payload` and `opportunity_versions.payload` include observation IDs; retained linked publications also use `origin_observation_id`. Equal content is not a reason to replace either reference. | ST07 |
| Alias and user saves | `opportunity_aliases`, `saved.user_id/opportunity_id`, profile/document/session/config ownership remain unchanged. No account or opportunity ID remap. | ST07 |
| Latest document ledger | `source_document_versions`, changes/retries and run links preserve latest-URL/history semantics. They cannot substitute for every historical `source_document_references` origin. | ST08 |
| Original archived files | Document digest/URL/archive key, `document_origins`, resource versions and page/cache records continue to resolve exact PDFs. Storage changes do not fetch, remove or re-extract originals. | ST06/ST07 |
| Derived caches and chat | Catalog records, opportunity versions, snapshots, official-document contexts and chat citations retain canonical evidence and current permission/decision checks. Cache presence is not source approval. | ST07 |
| Frontend review selection | `main.tsx` and `api.ts` submit numeric `observation_id` to `/api/admin/review`; preserve IDs and DTO shapes rather than exposing content hashes as replacements. | ST07 |
| Diagnostic-only proof fields | Logs/receipt counts and the observation witness are comparison evidence, not new source authority. Preserve original artifacts; create compatible new verifiers instead of editing their history. | ST07 |

The constraints above are verified **current source definitions**, not a fresh dump of live/cold database constraints. Some do not exist in schema 36 or the historically schema-56 copy yet. ST03/ST16 must qualify the exact actual version path.

Run-ID foreign-key dependants also include `contest_candidates.first_seen_run/last_seen_run`, `collection_manifests.run_id`, `collection_resources.first_seen_run/last_seen_run`, `source_document_versions.run_id`, `source_document_changes.run_id`, `source_document_retries.run_id` and `source_linked_offsets.updated_run_id`. Keep these values and the collection manifest/resource URL/source keys unchanged (ST08). Their payloads must not become a destination for displaced full snapshots. `source_runs.result` focus/reclassification expression indexes retain their current paths and meaning.

## 5. SQL projection and full-payload contracts

| Consumer | Current dependency / required adaptation | Owner |
| --- | --- | --- |
| URL/focus indexes and adapter | `payload::jsonb ->> 'url'`, `focus_opportunity_id`, plus `source_observation_run(run_id)` index. `Connection.execute` rewrites rowid/JSON syntax. Protected metadata must stay semantically identical; new columns cannot rely on SQLite fallback. | ST05 |
| `_new_observations` | Metadata fingerprint excludes the declared derived-field set, while documents/progress may require distinct history. Its hash is not the full raw-payload/root hash. Preserve its current empty-document/fingerprint fix and repeated-evidence semantics. | ST08 |
| `source_observations()` | Fetches up to 5,000 payloads then deduplicates `(source_id, json.dumps(payload,sort_keys=True,ensure_ascii=False))` and returns up to 500. Do not replace this semantic fingerprint with raw byte hash or hydrate thousands of documents blindly. | ST05 |
| `review_pages.observation_page` | Parses the full record before removing document page bodies; top-level act text, assessment evidence and other fields can remain in DTO. Metadata-only selection is safe only after output-equivalence tests. | ST05, endpoint ST07 |
| `_coverage_publications` | Reads URL, contest key, assessment fields/role status/missing/category, diary origin act URL/isolation. Keep these projection paths. It currently scans historical metadata; ST00 does not optimize unrelated coverage algorithms. | ST05 |
| `_coverage_documents` | Expands documents for URL/status and run collection mode, excluding reclassification. Keep array shape/status/IDs even if large text is referenced. | ST05 |
| `reassess._candidate_batch` | Requires `documents[].status='extracted'`, text JSON type `string`, and trimmed page text nonempty. A compact `null` would silently omit work. Replace with a storage-aware availability/read contract before compaction; do not equate a blob reference with accepted evidence. | ST06 |
| `current_reference` | Uses publication URL, source-run mode/check time, current document digest and exact latest historical origin; returns payload for downstream decoding. Keep URL/ledger predicate behavior and hydrate before full use. | ST06 |
| Discovery semantic binder | `_bind_observation` parses payload and checks `_semantic_record`; protect `SEMANTIC_FIELDS`, hierarchy/listing provenance, source/key/revision. A string being large does not make it safe to remove from identity metadata. | ST09 |
| Exact doc triggers | Insert/populate/update guards inspect `documents[].sha256/url`, match source via run and take parent share locks. Never remove those fields, disable triggers or broaden ownership to make compaction commit. | ST06 |
| Reference backfill CAS | `_lock_observation` checks ID/run ID, `octet_length(payload)`, exact physical payload equality under `FOR UPDATE`, then parent source under `FOR SHARE`. Reconstructed JSON is not equal to a compact physical column; replace that comparison with a fenced storage read token. | ST06 |
| Legacy current-publication check | `put_reviewed_opportunity` verifies job lease and invokes current source/document/page decision checks inside its publication transaction. Retain candidate/decision/policy/selection generations and source revision through commit. | ST06 |
| New-write preprocessing | `record_source_run` compacts authority entries, normalizes text, recovers source context, may refresh PDFs, then stamps source revision before assessment/persistence. Preserve this order for new ingestion. **Historical storage conversion must bypass these semantic/extraction operations** and use the lower-level storage codec only. | ST08; refresh fence ST06 |
| Repair/import tools | Direct recovery UPDATEs, old import schemas, raw MD5 witnesses and old packaged repository classes are not normalized-format capable by name. Gate or adapt before using a new candidate; preserve old proof scripts unchanged. | ST07/ST10 |

Initial text-path candidates are `documents[].pages[].text`, document text and `act_text`; they are **not yet approved for removal**. ST01 must protect every observed identity/SQL path and freeze actual representation policy. Evidence/URL metadata, notice identifiers, source definitions/revision, focus keys, semantic listing fields, validation IDs and array structure remain protected. Direct SQL availability checks must change before any text slot becomes a reference.

## 6. Commit/lock boundaries to carry forward

- Reference backfill: observation `FOR UPDATE`, then matching source-run `FOR SHARE`, checkpoint/ledger consistency and per-observation reference savepoint. Preserve its bounded row/byte/reference budgets.
- Reference trigger: validates metadata/source and locks observation/run parents `FOR SHARE`. Schema 57 reference immutability cannot be bypassed by a representation rewrite.
- Legacy publication: lease check, existing manual-review pool/catalog ordering where applicable, current canonical observation/page validation and registry-source revision/share locks through the earliest publication-capable write. `required_policy` uses the document validation lock; `selected_pages` resolves bounded current decisions.
- New ingestion: source offset/request generation, typed discovery key locks, resource origin/permission and job/outbox identity must remain current. Storage must use this existing order; adding a blob lock first can invert another writer's order.
- Same bytes do not imply same permission or same operation. Sharing physical content never replaces source-specific provenance or consumes a newer refresh request.

ST01 must freeze one complete cross-boundary order from the actual code; ST00 does not claim a new global lock algorithm has been proved. ST06/ST14 own real two-connection tests, including stale writers and source revocation.

## 7. Required test ownership

- ST05: mixed-format repository/listing/coverage equivalence, protected JSON indexes, current semantic fingerprint, admin DTO completeness and bounded hydration.
- ST06: `test_legacy_publication_commit.py`, `test_document_references.py`, `test_document_reference_backfill.py` plus current scope/reader tests; exact raw/read token races and reference-trigger identities.
- ST07: `test_legacy_validation_readers.py`, public catalog/snapshot/chat/official context visibility, manual review IDs and updated isolated verification tooling. No extraction on reads.
- ST08: `test_observation_dedup.py` progressive and non-progressive branches; preserve real changed/rejected/progress evidence while avoiding body copies.
- ST09: direct typed/derived writer tests, discovery/workspace semantic binds and source/run/document tuples.
- ST10: stable operation/receipt identity, lost lease/new request/crash-retry behavior; no cross-run clock reuse or unlimited retries.

These are required future regressions, **not tests executed in ST00**. Existing page/version/permission stores remain out of the normalization scope; reference and visibility regression checks are still mandatory.

## 8. Complete source-boundary ownership index

The following grouping is generated from the pinned source census; the JSON includes every matched line and its access requirement. No unowned row is deferred to an administrator.
| File | Boundary scopes and assigned owner |
| --- | --- |
| `backend/app/assessment.py` | ST06: `automatic_opportunity` |
| `backend/app/catalog_projection.py` | ST07: `invalidate_publication` |
| `backend/app/contest_workspaces.py` | ST09: `merge_workspace_aliases`, `record_workspace` |
| `backend/app/document_links.py` | ST06: `_attach_document`, `_link_context`, `collect_document_link`, `scan_document_links`, `schedule_document_links` |
| `backend/app/document_reassessment_refs.py` | ST06: `<module/schema>`, `reference_page` |
| `backend/app/document_reassessment_turn.py` | ST06: `current_reference` |
| `backend/app/document_reference_backfill.py` | ST06: `_checkpoint`, `_commit_batch`, `_lock_observation`, `_parse_observation`, `_prepare_batch`, `_reference_insert` |
| `backend/app/document_reference_schema.py` | ST06: `<module/schema>` |
| `backend/app/domain.py` | ST07: `<module/schema>` |
| `backend/app/extraction_jobs.py` | ST06: `reassess_archive`, `scan_archives`<br>ST09: `dispatch_extraction` |
| `backend/app/history_context.py` | ST07: `_associated_source`, `history_options` |
| `backend/app/ingestion_admission.py` | ST09: `_bind_workspace_record` |
| `backend/app/ingestion_continuity.py` | ST06: `_origin` |
| `backend/app/ingestion_discovery.py` | ST09: `_bind_observation`, `retain_derived_record`, `retain_record` |
| `backend/app/ingestion_gazette.py` | ST09: `_derived_run` |
| `backend/app/ingestion_inventory_ledger.py` | ST07: `_direct_inventory` |
| `backend/app/ingestion_listing.py` | ST09: `_commit_page` |
| `backend/app/ingestion_merge.py` | ST07: `_redirect_workspace` |
| `backend/app/ingestion_migrate.py` | ST07: `preview` |
| `backend/app/ingestion_migration_destination.py` | ST06: `assess_destination` |
| `backend/app/ingestion_migration_materialize.py` | ST06: `_candidate_grants`, `_retain` |
| `backend/app/ingestion_publication.py` | ST07: `_catalog_item` |
| `backend/app/ingestion_queue_manifest.py` | ST06: `_origin_owners` |
| `backend/app/ingestion_retirement_selection.py` | ST06: `_destination_proof` |
| `backend/app/ingestion_schema.py` | ST09: `<module/schema>` |
| `backend/app/ingestion_source_owner.py` | ST09: `_fresh_portal_owner` |
| `backend/app/legacy_publication_validation.py` | ST06: `opportunity_current` |
| `backend/app/legacy_sqlite.py` | preserved-offline: `__init__` |
| `backend/app/linked_resources.py` | ST06: `_enqueue_attachment`, `attachment_resource`, `register_link`, `store_linked_resource` |
| `backend/app/main.py` | ST07: `<module/schema>`, `catalog_documents`, `chat`, `review`, `source_runs` |
| `backend/app/migrate_document_links.py` | ST07: `_consolidate_batch`, `observation` |
| `backend/app/migrate_sqlite.py` | ST07: `<module/schema>`, `migrate` |
| `backend/app/notice_reconciliation.py` | ST07: `_candidates`, `_copy_origins` |
| `backend/app/platform_schema.py` | ST09: `<module/schema>` |
| `backend/app/postgres.py` | ST05: `<module/schema>`, `execute` |
| `backend/app/publication_jobs.py` | ST06: `_linked_publications`, `dispatch_publication_reassessment`, `reassess_publication` |
| `backend/app/reassess.py` | ST06: `_candidate_batch`, `run_reassessment` |
| `backend/app/repository.py` | ST05: `_coverage_documents`, `_coverage_publications`, `collection_coverage`, `history_sweeps`, `observation`, `source_changes`, `source_observations`, `source_run`, `source_runs`, `source_status`<br>ST06: `_archived_document_superseded`, `_duplicate_observation`, `_link_opportunity_evidence`, `_matching_notice`, `_matching_publication`, `_observation_clock`, `_proof_matches_origin`, `_reconsider_automatic_evidence`, `_reconsider_notice`, `_restores_notice_identity`, `_retry_parent_urls`, `_stable_notice_proof`, `_version_matches_notice`, `linked_document_offsets`, `pending_observations`, `put_reviewed_opportunity`<br>ST07: `followed_publication_urls`, `opportunity_observations`, `public_records`<br>ST08: `_materialize_source_run`, `_new_observations`, `_persist_source_run`, `_record_document_retries`, `_record_document_versions`, `_save_document_progress`, `record_source_run` |
| `backend/app/review_pages.py` | ST05: `observation_page` |
| `backend/app/scheduler.py` | ST10: `_harvest`, `_run_source`, `run_backfill_once`, `run_history_due` |
| `backend/app/search_coverage.py` | ST05: `search_coverage` |
| `backend/app/worker.py` | ST10: `run_requested_history` |
| `backend/app/workspace_backfill.py` | ST06: `backfill_workspaces` |
| `tools/audit_ingestion_coverage.py` | ST07: `latest_collections` |
| `tools/recover_database.py` | ST07: `compact_observations`, `replace_observation` |
| `tools/replay_c12_cgu_allocation.py` | ST07: `runTest` |
| `tools/validate_c12_production_copy.py` | ST07: `<module/schema>` |

Indirect consumers recorded separately in JSON include source preprocessing/authority compaction, publication-context recovery, PDF refresh, official/chat context, snapshot publication, V12 verification/fingerprint helpers and frontend API review fields. Private `inspect_copy.py` and P12 `proof/read_smoke.py` retain their original evidence role; compatible new helper versions are needed for normalized storage, owned by ST07.

## 9. ST00 disposition

Inventory/ownership complete; source code stable; no data/reference mutation. **ST01 can proceed.** Existing P12 is still incomplete/on hold. Candidate availability and clean identity are verified; fresh full data/integrity/private/reference qualification remains the explicit ST16 gate COLD-01, not an implicit approval.

Strongest alternative considered: map only `Repository.observation()` and `_persist_source_run`. Rejected because typed and derived inserts, JSON SQL filters, triggers, comparison fences and operational helpers bypass those getters/writers. The line-level inventory makes those obligations visible without broadening ST00 into implementation.
