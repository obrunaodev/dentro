# ST05 — Compatible repository reads and metadata selection

**Complete: PostgreSQL read integration and isolated regressions. Not deployed; normalized ingestion writers remain unconnected/disabled.** No existing database, source evidence, manifest, private reference, other draft or running service was changed.

Baseline: clean `631660a`, branch `codex/v12-pdf-fallbacks`, `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Started **15 November 2026 00:41:13 UTC / 14 November 21:41:13 BRT**; deadline **01:26:13 UTC / 22:26:13 BRT**. Execute only ST05 in this turn. The containing commit is identifiable with `git log -1 -- docs/verification/observation-storage-ST05.md`.

## Delivered

- `observation_reads.py` selects IDs/source/generation/fingerprints in **128-row keyset batches**, then hydrates only necessary observations through ST04. The original **5000 candidates / 500 results**, descending order, run-filter behavior and independent source origins remain.
- `PostgresRepository.observation()` and `.source_observations()` delegate to that canonical path. Review pagination delegates through a PostgreSQL-specific method. Shared inline-only base getters remain for the explicit legacy-file adapter; runtime still selects PostgreSQL exclusively. No SQLite fallback was added.
- `observation_semantics.py` reproduces the former `json.dumps(payload, sort_keys=True, ensure_ascii=False)` convention, including default separators and Python numeric distinctions. Its digest/policy is separate from raw SHA, snapshot identity and PDF validation policy.
- New additive schema **62** stores only immutable `(observation ID, storage generation, canonical policy, original hash/length, semantic hash)` metadata. It contains no second document payload. No historical migration was renumbered and no startup history scan/backfill was added.
- Common preparation computes the semantic key outside publication locks; common storage saves/verifies it in the same transaction. A stale-generation key cannot describe changed content. Explicit same-representation indexing through the existing store/token API now avoids rewriting the observation, including its xmin; it can support the later bounded warmup/migration worker.
- The codec exposes manifest-only and individual-literal verification for review projection. The storage reader verifies metadata and returned document/act text without fetching omitted page bodies. This projection issues **no full-content read token** and does not claim to verify excluded bytes.

One correctness adjustment is intentional: source JSON fields named `id` or `run_id` can no longer replace authoritative PostgreSQL event IDs in runtime DTOs/cursors. Dictionary keys/shapes otherwise remain unchanged; underlying original JSON and all database IDs remain untouched. This closes a source-field collision at the read boundary rather than remapping history.

## Deduplication and compatibility cost

Raw JSON SHA is not semantic equivalence: key order, whitespace and escape spelling can differ while parsed Python JSON is equal. PostgreSQL JSONB equality also cannot replace the old rule: `1`, `1.0`, `-0.0` and `0.0` have distinct old canonical spellings. Generation-bound semantic keys preserve that rule; source ID remains part of deduplication. A run-specific listing still keeps repeated rows.

Readers do **not** populate keys or normalize data. Unindexed legacy candidates retain a bounded compatibility path: SQL computes an exact UTF-8 SHA for the current candidate batch, Python reuses already-seen raw identities, and genuinely different raw forms are parsed as needed to preserve old equivalence. The SQL result contains metadata/hashes, not candidate payloads.

This does not make legacy inspection free: hashing an unindexed large body still reads that body in PostgreSQL, and different raw spellings may need separate parsing. The bound is the existing candidate ceiling, processed in small batches; there is no new whole-history query. **ST11–ST12 must explicitly warm/index the relevant historical cohort before claiming indexed-path performance for it.** No background warmup, on-read write or hidden startup scan exists. The default inline-mode store plus a verified token can add a key without changing the original row/xmin, as tested.

The full listing DTO still includes its historical returned text. Its aggregate response size therefore depends on the selected records; no silent truncation or new total-output limit was introduced. The synthetic 500-small-record test verifies peak traced memory below 32 MiB, not a production-scale large-PDF memory certificate. ST15 remains responsible for representative full-response measurements.

## Review projection and integrity

Review output retains top-level `act_text`, document `text`, unknown metadata, exact URLs/archive identity and the existing `extracted_pages` count. It removes only document `pages`, as before. Required returned literals are fetched in bounded batches and checked against their blob digests.

`extracted_pages` remains a **stored page-record count**, not proof that every omitted page body is currently intact or accepted. A corrupt omitted page does not enter the review DTO; full `observation()`/listing hydration still fails closed on that corruption. Bad returned act/document text or invalid manifest metadata fails the review read. Projection validation is not candidate/page/source approval and cannot substitute for ST06/ST07 canonical publication/chat checks.

Reads use a repeatable-read snapshot for metadata selection and hydration, preserving the coherent view formerly supplied by one payload SELECT. A real concurrent update after metadata selection returns the older coherent result; the next read sees the update. Commit-time source/decision/lease fences are still the separate ST06 obligation.

## ST05 inventory disposition

| Matrix boundary | Disposition / evidence |
| --- | --- |
| PostgreSQL adapter/schema registration | New metadata schema registered/fingerprinted; version 62 is the sole new allocation. Existing URL/focus adapter expressions are unchanged. |
| `source_observations`, `observation` | Runtime-specific canonical overrides; mixed-format, source separation, exact semantic dedup, generation invalidation, missing ID and reserved-ID tests pass. Offline base behavior is preserved explicitly. |
| `review_pages.observation_page` | Existing validation/pagination envelope retained; mixed pages and intervening new runs keep cursor order. Returned act/document text is restored; excluded page blobs are not fetched. |
| `_coverage_publications`, `_coverage_documents`, `collection_coverage` | Audited metadata fields remain inline. Before/after conversion outputs and document status counts are identical; no full-body hydration added. These counters describe stored collection metadata, not current blob/page acceptance. |
| `source_runs`, `source_run`, `source_status`, `source_changes`, `history_sweeps` | Continue reading independent run/version summaries. Tests cover unchanged outputs across conversion plus nonempty latest historical sweep, retry and change records. No observation representation decoding is required. |
| `search_coverage` | Separate collection-manifest reader remains unchanged; nonempty listing-complete summary test passes. |

Remaining raw classification/backfill readers stay owned by **ST06**, and catalog/chat/API/tool consumers by **ST07**. Neither stage is claimed complete here. Normalized writes cannot be enabled merely because the ST05 getters now support them.

## Regression evidence

**22 new PostgreSQL reader cases** cover all rows above, plus:

- 5100 indexed duplicates: the original candidate boundary is retained, one returned-body blob query, at most 50 total read queries, no candidate payload column returned.
- 1101 exact unindexed legacy duplicates: one body fetched into Python, at most 16 queries; compatibility hashing remains server-side/batch-bounded.
- 500 distinct results: same ordering/cap and traced-memory bound. Run-specific duplicates stay visible.
- Byte-different Unicode/whitespace equivalence; Python numeric distinctions; independent sources; existing long URL/focus expression-index results and original archive metadata.
- Returned corruption refuses full/projection reads as appropriate; stale keys are ignored by generation; GETs issue no INSERT/UPDATE/DELETE or key backfill.
- Fresh/repeated schema initialization preserves user saved links, event IDs and immutable keys. Explicit key warmup preserves original payload/run/generation/**xmin**.

The earlier three reader failures were test-fixture issues: two store calls lacked their required open caller transaction, and an assertion confused a SQL hash input with a returned payload column. The tests now open their transactions and inspect actual cursor column names. No store transaction check was weakened. The initial existing review test also exposed a missing `pypdf` in the minimal test environment; the already-declared requirement was provisioned into a **new ST05 environment**, leaving the ST04 environment unchanged.

Final command, with the owned test URL and `PYTHONPATH=backend:backend/tests`:

```sh
python -m unittest test_observation_reads test_observation_storage test_observation_storage_schema \
  test_observation_content test_source_text test_authority_storage test_review_pages test_observation_dedup
```

Verbatim result from `release-reader-tests.log`, **exit 0**:

```text
----------------------------------------------------------------------
Ran 114 tests in 50.479s

OK
```

Proof directory: `/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st05-0hk3enkp`. It contains disposable synthetic/corruption fixtures, not a qualified real-data copy. Native PostgreSQL **14.13**, private Unix socket/port 56463, no network listener, 32 MiB shared buffers / 20 connections; Python **3.12.7**, psycopg **3.3.9**, pypdf **6.21.4**. Both packages were existing declared requirements; no dependency/lock file or application image changed. PostgreSQL **16** remains untested in this run and a release qualification gate.

Compilation, source/AST checks and whitespace checks pass. Of the 47 original source-census files, 45 match starting commit `631660a`; only planned PostgreSQL registration/overrides and review delegation differ. Codec/store files added after that census were changed only for this phase's metadata/projection interfaces. Existing plan/verification drafts were not edited. Test logs, source hashes and runtime identity are retained; the owned test database was stopped with its files preserved. No iaia/SSH/GPU, existing service, live/candidate data, P12 checkpoint or full restore/COPY was used.

Strongest alternatives considered: raw SHA or JSONB equality as listing identity, and fully hydrating every candidate to deduplicate. Rejected because the first two change old equivalence and the last recreates the demonstrated memory/transfer amplification. Full-document hydration for review was also rejected because the endpoint intentionally omits page bodies; separately verified projection preserves the returned text without implying omitted-body integrity.
