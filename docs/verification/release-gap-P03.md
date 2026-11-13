# P03 — Exact observation/document references

Scope: metadata storage and observation ingestion only. Baseline: `0392ddf`, in the initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-13 20:41:58 UTC; deadline 21:26:58 UTC. No deployment or live database change is included.

## Existing storage and choice

`extraction_jobs.reassess_archive` currently searches whole runs from `source_document_versions`, with a historical payload-substring fallback. That ledger stores the latest source/URL hash and run, replacing earlier URL versions; it does not identify the exact observation containing each document. `document_origins` has archive/provenance information without observation IDs. Resource-version and linked-resource provenance do not provide a complete reference for every retained observation/PDF pair. There was no complete indexed exact relation to reuse.

The additive `source_document_references` table stores only SHA-256 digest, observation ID, source ID and document URL. Its primary key starts with digest, then observation ID and URL, supporting exact lookup and later bounded traversal. A separate observation index supports identity checks. It contains no document/text payload, current-version pointer, validation result or acceptance flag. A historical reference is not permission to publish its contents.

The highest existing schema declaration was 56; the old PostgreSQL initializer fixture verifies that version before migration. Version 57 is reserved by the new module alone. No historical migration declarations were edited. The new schema participates in the PostgreSQL initializer fingerprint and commits atomically; SQLite installs the new relation/triggers in an explicit transaction.

Strongest alternative: application-only inserts in `repository._persist_source_run`. Rejected because listing/discovery writers and direct maintenance ingestion also insert observations. Database triggers cover all these write paths in the same transaction, without modifying their payloads or duplicating reference-generation logic in each writer.

## Write contract

- Every newly inserted observation creates one reference per distinct valid `(digest, URL)` in its documents array. Its source comes from the owning run, not the document payload.
- Duplicate references coalesce. Repeated reclassification reuses its existing observation and references through the existing idempotent run path.
- Inserting a reference must match the exact hash/URL pair in that observation and its owning source. Matching a hash in one PDF and a URL in another is insufficient.
- References cannot be rewritten or deleted. Referenced observation IDs, document pairs and source identity cannot be changed in place. Nonidentity enrichment and additional documents remain supported; correcting identity requires a new observation.
- PostgreSQL locks the checked observation and run until reference commit, preventing concurrent parent changes from invalidating a successful identity check. A bounded two-connection test covers the source lock and retry after rollback.
- PostgreSQL has an observation foreign key. SQLite's existing observation table has an implicit rowid rather than a declared ID, so equivalent insert/update/delete guards are used without rebuilding that historical table. This retains the application's existing rowid identity contract.
- PostgreSQL functions bind their owning schema at installation. Existing `dentro_application` credentials receive SELECT/INSERT for the new relation; tests use a nonsuperuser application login created before migration.

`source_document_versions`, `_new_observations`, the extraction/validation decisions, ownership algorithms and reassessment consumer queries are unchanged. The new table is populated by the database after each observation write, including both progressive and batch insertion branches.

## Acceptance evidence

The regression module exercises both SQLite and PostgreSQL:

| Requirement | Evidence |
| --- | --- |
| Multiple PDFs in one observation | Two different file/hash pairs retained through both insertion modes. |
| Identical bytes from independent origins | Two sources and multiple URLs retain separate references. |
| Same URL changes bytes | Historical hash A and newer hash B remain; joining the unchanged latest ledger selects B, including after an older run arrives late. |
| Retry and duplicates | Duplicate document entries/direct insert coalesce; repeated reclassification reuses the existing run/observation. |
| Foreign or cross-paired identity | Wrong source, hash, URL, nonexistent observation and hash-from-one/URL-from-another are rejected. |
| Atomicity | Forced transaction rollback leaves neither observation nor reference. |
| Identity preservation | Mutation/removal is rejected; content enrichment and an additional document succeed. |
| Existing rows and users | Two initializations preserve old payloads, profiles, region settings and latest ledger; runtime login can ingest afterward. |
| No startup backfill | Existing hashed observations remain unindexed after both initializations; only a subsequent observation write creates a reference. |

Final test commands, counts, source hashes, baseline comparison and runtime shutdown are recorded in the companion JSON receipt and the final verification below.

## Limits and preservation

Historical completeness is deliberately not claimed: P04 owns bounded historical backfill, and P05 owns replacement of unbounded reassessment queries. P03 does not by itself speed up that consumer or resolve the open release review. It adds the indexed identity those later changes require. This is backend storage functionality with no browser interface.

Tests use only the preexisting task-owned local CPU client and isolated PostgreSQL container, with no exposed database port, external network route or GPU access. No package/image was added. Other application containers, iaia services, live data, GPU configuration, original drafts and previous verification receipts are unchanged. Private logs are under `/Users/bruno/.local/state/dentro/p03-20261113`.

## Final verification and remaining gate

```text
Ran 19 tests in 4.420s

OK
```

This final acceptance run includes explicit PostgreSQL DDL reapplication, existing runtime credentials and the two-connection source lock. Its exact application/test hashes match the companion receipt.

The broader candidate ran 167 tests in 108.472s with 7 failures and 3 errors. An unchanged `0392ddf` export ran the same 148 existing cases in 101.246s with exactly the same 10 failing case identities. The 19 new acceptance cases pass; this comparison does not turn the inherited failures into passing checks. Existing failures include absent Docling `/models` artifacts and legacy extraction/catalog assertions. Their full identities remain in the private comparison receipt.

An additional 40 reader/commit checks ran in 42.533s: 39 passed and one failed (`LegacyReadersTest.test_current_selected_text_survives_false_legacy_flags_and_missing_processing`). Its fixture could not find an expected native page in `select_pages`. A similar fixture setup failure appeared in an earlier commit test and passed on later runs. The additional reader failure has NOT been proven to exist on unchanged code, and its cause is unresolved; it is not dismissed as harmless or fixed by this storage change. The broad final run and final focused run use identical application bytes; the focused run additionally strengthens only the migration regression test.

P03's storage acceptance tests pass, but broader release approval remains blocked. No P04/P05 work was started. The 45-minute task budget was exceeded during verification; investigation is stopped with this result preserved. Only final evidence capture and clean task-database shutdown were performed afterward. Other drafts, live data and services remain unchanged. `git diff --check` and changed-file Python syntax checks pass.
