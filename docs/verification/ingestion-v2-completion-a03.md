# A03 — gazette indexing verification and partial fix

2026-11-09. Owner A; base `37c8457`; started 18:29:11 São Paulo. Scope: clean source worktree, CPU-only and isolated SQLite/PostgreSQL; no live data, GPU or unrelated drafts touched. **Status: incomplete.**

## Implemented

A source's existing coverage endpoint counted only editions that had reached `gazette_indexing`. A discovered edition, including a supplement with a pending or failed download, could therefore be absent from the user-visible gazette counts. The source detail now includes the additive `awaiting_index` count of *current-reader, current-record* edition acquisition requests whose current bytes have not yet been handed to indexing. The browser reports this count per source. An unknown or outdated reader reports `null` rather than a misleading zero. Requests are grouped for each bounded batch of selected sources rather than scanned once per source. This counts known retained edition requests only: it cannot identify an undiscovered supplement or claim source completeness. Source details also report the number of distinct pages currently rejected by the edition index, with an explanation that layout/OCR processing is still needed; this is a status display, not an automatic fallback.

A separate regression reopens the repository between the first and second turns of a nine-page edition, proving the stored page cursor resumes. Existing tests exercise a candidate after page eight, unresolved unreadable pages, shared native-page reuse for two isolated acts, and a current lane alongside a historical lane. The pending-edition test proves stale reader requests do not count and a materialized request stops being pending. The original test failed in both database variants with `KeyError: 'awaiting_index'` before the fix.

## Official bounded canary and remaining defect

Downloaded the previously recorded official public edition `https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf` with a 15-second request limit. It had 69 pages, 992,491 bytes and SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`. In a temporary isolated test that injected these bytes into the existing synthetic listing fixture, nine bounded turns indexed all physical pages. Nine pages passed native quality validation, 60 did not; state was `partial`, with 112 accumulated gaps. The act-boundary recipe in that fixture was synthetic and not a TCE-MG source recipe: the gap count includes unknown act boundaries and is not an official coverage count, and this is not an end-to-end publisher acquisition or catalog replay. The first eight page-quality reasons were `native_parsers_disagree_on_numbers` for page 1 and `table_or_column_layout` for pages 2–8; page 2 contained 7,304 native-text characters. A separate Poppler check returned 4,177 bytes on page 2. Rejecting these pages as confirmed act evidence is correct; the missing part is recovery, not a reason to bypass validation.

`advance_edition` currently advances past native-rejected pages, records gaps, and ends `partial`. `schedule_edition` accepts only `ready`/`running`. A cached accepted layout/OCR page can be preferred by `_cached_pages`, but no gazette-specific escalation queues that processing and safely replays the earlier act boundaries. A reproduced reindex defect where `gazette_index_pages` retained the old page acceptance has been fixed: its acceptance now updates under the existing fenced indexing transaction. The SQLite/PostgreSQL regression covers both rejected-to-accepted and accepted-to-rejected changes after a new listing revision. Previously produced unresolved acts/decisions also require current-generation reconciliation; do not simply delete them or reset the cursor without preserving and invalidating dependent evidence. The existing scope/window ledger writes listing enumeration, not a complete `edition_indexing`/`candidate_processing` coverage chain. Unknown supplements and OCR/layout dependency failures cannot yet be fully explained from this count.

A safe follow-up needs bounded layout/OCR requests using the existing CPU admission pool; a durable page/dependency cursor; current digest/reader/authority and lease fences; accepted-page cache updates; and transactional replay/reconciliation of act boundaries, old grants and published decisions. Test process death, stale ownership, partial progress, no duplicate tasks, source revocation, and whether resolved page gaps change completion only when every edition and known supplement is accounted for. The exact approach requires review against the existing ownership and projection contracts; do not weaken numeric/layout quality checks or treat a single edition as proof of nationwide coverage.

## Verification

Prepared image `dentro-ingestion-v2:test`; isolated PostgreSQL `postgres:16-alpine`, test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`; no GPU. After the final backend changes, `python -m unittest test_ingestion_gazette test_ingestion_gazette_cpu test_ingestion_history_frontier test_ingestion_account_coverage -q`, with `PYTHONPATH=backend:backend/tests` and isolated `DENTRO_TEST_DATABASE_URL`, returned:

```text
Ran 72 tests in 53.407s

OK
```

The official-edition test above returned:

```text
accepted_page_counts: [(0, 60), (1, 9)] gaps: 112
Ran 1 test in 4.508s

OK
```

The `OK` means the canary verified the expected **partial** disposition and bounded cursor; it does not mean the full edition was extracted successfully. An earlier exploratory canary expected at least one accepted page in the first 16 and failed; that failure prompted the quality investigation. An earlier focused command used incorrect test class names and failed; the corrected targeted command passed four cases on SQLite/PostgreSQL.

Frontend `NODE_PATH=/Users/bruno/projects/dentro/frontend/node_modules node --test test/ingestion-coverage.test.cjs`:

```text
# tests 10
# pass 10
# fail 0
# skipped 0
```

Existing TypeScript `tsc --noEmit` exited 0. A focused reindex regression failed on SQLite and PostgreSQL before the page-acceptance fix, then passed on both databases after it. Browser end-to-end validation was not run; no deployment occurred. The temporary test database was stopped.

Strongest alternative: classify dense native pages as readable and accept their text despite failed number/layout verification. Rejected because mixed columns or conflicting numeric evidence can attach an act to the wrong concurso or produce incorrect facts.

## Subsequent generation fence

The old act verifier compared publisher, revision, date, issuer and boundaries but did not compare the act's `index_generation` with the current edition generation. On a new listing revision with the same edition date, `evidence_context` incorrectly continued authorizing an act from the superseded index. The new check rejects such old evidence until the new indexing generation reproduces it. It also causes an existing resource grant to fail its normal permission recheck during that interval; it does **not** by itself retract already-published catalog facts.

The targeted `test_superseded_index_generation_cannot_authorize_old_act` failed on both SQLite and PostgreSQL before the fix (`RouteChanged not raised`). After the fix, with both context and resource-permission assertions:

```text
Ran 2 tests in 2.357s

OK
```

Any future automatic layout/OCR repair still requires provenance beyond this fence: the scanner and isolated-unit/fact paths now preserve a verified stage and text hash per page for mixed native/layout/OCR/vision acts; legacy single-stage locators remain supported. This is a provenance prerequisite only and does not start any fallback worker. Moreover, current indexing can publish accepted acts before an unreadable page is repaired: replay must fence and reconcile obsolete acts, grants and projected facts. A blocking pre-pass is not an adequate substitute, since an unavailable layout worker would prevent later readable native candidates from progressing. Keep A03 incomplete until these behaviors are implemented and independently tested.

The broader gazette, CPU, history, account-coverage, admission, container and linked-permission suites then returned:

```text
Ran 164 tests in 124.372s

OK
```

This broad run began before the targeted test gained its additional grant-permission assertion; that updated targeted test was run separately on both databases and passed as recorded above. The edition-generation fence has not been deployed.

## Mixed-stage act evidence prerequisite

A gazette index can reuse already-validated page caches generated by other processing. Previously it discarded the stage of each cached page and created a locator interpreted as all-native. A synthetic four-page act, with native, layout, OCR and vision page versions, failed on clean baseline `f349f16` on both SQLite and PostgreSQL (`waiting` instead of `succeeded`). The revised pipeline pins each relevant page's extraction stage and text SHA-256 into the act locator when a non-native page is involved. Admission rechecks the map against the indexed act; isolated-unit reads, facts and continuation lookups use the specified stages. Existing locators without a page map keep their previous behavior. Vision here means reading a previously validated cache; no GPU, model or new OCR work ran.

The regression covers rejected competing native layers, a continuation from OCR to its layout predecessor, and rejection of altered stage and page text. The targeted four-stage and cached-vision tests returned:

```text
Ran 4 tests in 2.284s

OK
```

The final SQLite/PostgreSQL unit, gazette, CPU, facts and table-continuation suite excluded four instances of two table tests that independently fail on clean `f349f16`; it returned:

```text
Excluded previously failing baseline cases: 4
Ran 84 tests in 73.034s

OK
```

A separate linked-act canary test also fails on clean baseline (`ingestion_listing` becomes `blocked` instead of `ready`); do not hide that existing release issue. The real 69-page official sample was replayed again after this change and still reported 60 unaccepted pages and a partial edition; no automatic layout/OCR repair was added. The cached-vision regression is synthetic and assumes an already-validated cache, not a new Qwen verification. This change has not been deployed.
