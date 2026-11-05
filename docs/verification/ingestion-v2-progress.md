# Concurso ingestion v2 — implementation progress

Status on 2026-11-05: **application code `50f11e5` and schema 36 are deployed and resumed on the bare metal; the redesigned v2 collection route is not activated.** Later implementation continues locally. This is a progress receipt for the [specification](../specs/concurso-ingestion-v2.md), not acceptance of all five releases. The [current deployment receipt](ingestion-v2-deployment-50f11e5.md) distinguishes installed code from active collection.

## Current local checkpoint — resumed 2026-11-05

The committed local checkpoint includes the native-preview recovery, HTML lifecycle and auxiliary evidence changes described below; committed schema remains 36. Generic bounded institutional hierarchies (`7a4b80d`), archived HTML repair (`b89510e`) and opening-PDF identity verification (`401b394`) are implemented and tested. All remain opt-in; they have not replaced production collection. The earlier frozen runtime tree `52295aa79935ce477ad770ccf9ee4a84e7ed287c` passed `Ran 1132 tests in 886.382s` / `OK (skipped=3)`. The three skips require the separate Docling/artifact runtime. This is the ingestion-pattern suite, not the entire backend suite, and it predates the pending-publication API change and subsequent schema-36 changes.

Public catalog reads now expose pending publication without creating queue work (`bcf562c`). The isolated SQLite/PostgreSQL run reported `Ran 38 tests in 26.786s` / `OK`, with no skips; frontend tests reported 78 passed, zero failed or skipped, and build/typecheck passed. An actual browser check against an isolated synthetic account showed the last published catalog alongside the pending-publication banner and source-gap explanations, with no console warnings/errors. The [browser screenshot](ingestion-v2-browser-source-change.jpg) is synthetic acceptance evidence, not production data.

Independent ownership proof tracking is committed (`a43600f`): replacing a workspace identity or merging its alias does not discard the invalidation dependency of another active proof, and required retractions are dispatched after account source removal. Its frozen tree `9e9bccd63e4182776a9c8f18605d63742d15c588` passed `Ran 66 tests in 117.316s` / `OK`, with SQLite and PostgreSQL enabled and no skips. This is local verification, not production deployment. The generic institutional-section parser (`b71243f`), original-byte scoped replay (`ececcbe`) and gated recipe acquisition (`79f7baf`) are committed. Scoped replay passed 29 isolated tests; acquisition passed 37 focused tests and 358 collector tests, with five host-dependent collector checks skipped. The current-root and scoped opening-PDF workflow is committed (`4a000f5`). Frozen tree `3c90113eb7fe88c8640976ba9db61e489fd3e238` passed `Ran 93 tests in 75.270s` / `OK`, with SQLite and PostgreSQL enabled and no skips. Actual supervised CPU cases cover native PDF admission, wrong-issuer and sibling-opening rejection, unchanged native receipt/budget reuse, section withdrawal/catalog retraction/restoration, stale completed CPU results and private large-context-file cleanup. These local fixtures do not establish full source-family coverage. BCB's eight archive groups and one authorization interface section are not nine verified concursos, and unresolved continuation controls prevent a completeness claim.

The earlier 989-test broad run failed on two contradictory attachment fixture inputs; corrected tests and the later frozen regression pass, but the failed run is not relabelled successful. CEFET replay inventories 51 candidate leaves, including seven technical editions; dates, employer, lifecycle and institution-wide exhaustion remain unconfirmed. TCE decoding and TRF6 hierarchy/opening-PDF fixtures now have focused evidence, but neither establishes full source-family coverage. Full official canaries, real populated-v2 migration/rollback acceptance and controlled cohort activation remain outstanding. The [actual populated-copy schema-35 rehearsal](ingestion-v2-schema35-populated-rehearsal.json) completed with exit zero and empty stderr: both initialization runs preserved all 30 checked table signatures, including 1,420,905 queue rows and 28,809 immutable resource versions; 16 sampled archive hashes matched. It did not exercise populated-v2 rollback because the copied cohort contains zero v2 workspaces. The successor [schema-36 rehearsal](ingestion-v2-schema36-populated-rehearsal.json), pinned to `4a000f5`, also completed with exit zero and empty stderr: both schema initializations were idempotent, every checked table signature matched the schema-35 checkpoint, and the same 16 archive samples matched. Neither run changed production or activated v2 routes.

The [CGU original-evidence canary](ingestion-v2-cgu-canary.json) identifies a separate JavaScript transport gap: the canonical organizer page loads, but its event API lies outside the approved page namespace. An isolated probe with a narrowly supplied API permission observed one event and eight attachment variants (four PDFs and four HTML files), matching the API inventory. No PDF content or legal notice identity was verified. Two offline replay tests pass. The browser now retains bounded denied dependency observations (`949a746`; 16 isolated tests in 4.089 seconds, no skips), with credential-bearing/unknown-query URLs omitted and unavailable script attribution explicitly marked. This is internal transport evidence, not automatic API authorization or a browser UI. Exact auxiliary transport qualification remains unimplemented; production permissions were not widened.

Blocked current listings now receive a separate 24-hour recheck deadline (`042db84`), while successful coverage timestamps remain unchanged. Frozen tree `856264c144f7e6c364176492df2f496d05b41659` passed `Ran 30 tests in 18.313s` / `OK`, SQLite/PostgreSQL with no skips. Manual refresh remains immediate; historical frontiers and unchanged record budgets are preserved. Exhausted current transport jobs now recover in finite daily retry episodes (`50f11e5`), retaining the unfinished cursor and coalescing the latest requested window. Its isolated SQLite/PostgreSQL run passed `Ran 14 tests in 15.078s` / `OK`, with no skips; this does not establish source coverage.

The frozen `50f11e5` checkpoint passed the full ingestion-pattern regression: `Ran 1216 tests in 975.953s` / `OK (skipped=3)`, with PostgreSQL enabled. It separately passed the three real CPU Docling consumers: `Ran 3 tests in 56.276s` / `OK`. The existing Docling image and cached model artifacts ran with network disabled, two CPU cores, 4 GiB RAM and no GPU. Those tests verify layout consumption and vacancy-table role/regime extraction; they do not prove every PDF is readable. The ingestion-pattern result does not supersede the known failing baseline of the entire backend suite. This checkpoint is now deployed as the compatibility release; source routes remain inactive.

Generic menu-detail inspection is committed (`ceba4f9`): each leaf retains independent current membership, only an observed matching detail heading and opening row can authorize a PDF preview, and removed or changed membership retracts dependent results. Previously issued menu grants without this proof are revoked without deleting their evidence. The immutable combined SQLite/PostgreSQL run reported `Ran 44 tests in 40.616s` / `OK`, with no skips. Additional grant/projection and protocol-transition runs passed 42 and 58 tests respectively. Recipe requalification (`d8401e6`) upgrades the capability only after a successful actual publisher probe; its broader source-validation/discovery run passed 61 tests with eight PostgreSQL skips, and those eight PostgreSQL tests separately passed in 4.646 seconds. The frozen `d8401e6` full ingestion-pattern regression passed `Ran 1246 tests in 1060.606s` / `OK (skipped=3)` with PostgreSQL; the three real CPU Docling tests separately passed in 55.938 seconds. These features remain local internal backend behavior, with no new source-management browser interface. At this checkpoint the original CEFET native issuer remained unconfirmed; the subsequent parser result below supersedes that limitation for this one captured PDF.

Native employer alias verification (`642933b`) now accepts the full institution name and acronym explicitly declared in the same operative statement, without creating a global alias. Its frozen SQLite/PostgreSQL run passed `Ran 82 tests in 125.041s` / `OK`, with no skips, including the original CEFET PDF through verified identity, admission and current ownership. Atomic unconfirmed-preview retention (`568b21b`) passed `Ran 61 tests in 112.856s` / `OK (skipped=1)`; the skip is the PostgreSQL-only read-committed race in the SQLite class, and the actual PostgreSQL race passed. Accepted native text now survives all four identity-failure paths. A late failed worker cannot overwrite a newer preview; the same real database race failed before the fix. Automatic policy requalification of older failed records is still being implemented. These later commits are not part of deployed `50f11e5` and are not covered by its full regression result.

Auxiliary API primitives (`ec3e033`) passed six focused tests, including original CGU evidence. They retain one provisional event separately from its eight publication variants, exact transport receipts and parent-authority checks. They are not wired into source acquisition, current-head invalidation or the catalog. No production API/CDN permission was expanded; the browser evidence and shared worker integration remain in progress.

Current native-preview recovery is committed (`58232b5`, `e696442`, `841f5e8`). A global bounded producer reinterprets accepted stored native text without new downloads or CPU extraction, while a legacy preview lacking retained output can use one budgeted archived CPU turn. Invalid persisted inputs produce explicit inspection diagnostics instead of stopping the global scheduler. Missing archives and restored official menu membership have finite recovery episodes; unchanged exhausted jobs and explicit user cancellations retain their state. Focused SQLite/PostgreSQL verification includes `Ran 42 tests in 81.558s` / `OK (skipped=4)`, the later malformed-marker correction `Ran 4 tests in 8.378s` / `OK`, and restoration `Ran 40 tests in 93.176s` / `OK (skipped=3)`. The skips are backend-specific concurrency cases in the SQLite class; their PostgreSQL counterparts executed. This is backend behavior with no new browser interface. Requalification of previously active cached grants is separate work and is not complete.

[HTML lifecycle facts](ingestion-v2-html-lifecycle.md) are committed (`de68b46`). Official owned HTML can now provide registration, reopening and homologation proposals with selector/character-range citations, without inventing physical PDF pages. Immutable SQLite/PostgreSQL runs passed 86 adjacent tests and the final 21-case HTML matrix, both with no skips. This does not establish HTML role-inventory completeness or resolve ambiguous edition references.

Exact browser response capture (`03352c2`) passed 25 combined browser tests. The [actual CGU capture](ingestion-v2-cgu-browser-capture.json) completed CPU-only in 2.12 seconds, preserving the numeric-query API URL, original JSON, script hash and DOM. Eight API filenames each matched one actual DOM anchor; no CDN path was constructed or fetched. Auxiliary semantic heads (`ee8fd19`) passed 15 SQLite/PostgreSQL tests without skips. Four-object archived replay (`b1d73e8`) now retains and replays the original shell, script, rendered DOM and API bytes. The source-reader integration and organizer-native ownership path are still being implemented; these foundation commits alone do not publish a concurso.

The [official TRF6 populated-copy replay](ingestion-v2-trf6-populated-partial-rehearsal.json) reached native identity verification, one owned resource and bounded fact processing, then failed a rehearsal assertion that incorrectly counted 85 pre-existing shared page-cache records as new extraction. All 34 protected original table signatures and 16 sampled archive hashes were subsequently verified unchanged. The failed run did not reach catalog checkpoint/restore/resume and is not a passing rollback receipt.

After a separately retained SQL-placeholder failure and successful read-only preflight, the [catalog-only continuation](ingestion-v2-trf6-catalog-resume-complete.json) completed with exit zero: actual projection/publication leases were superseded after route pause, checkpoint/restore advanced the revision, and resume published without repeating extraction. All 34 original-table signatures and the 16 archive samples matched afterward. The actual concurso remained preliminary because IT roles, regime and workplace were unconfirmed. This proves the isolated preliminary-cohort mechanics, not rollback of real confirmed active v2 content; that latter gate remains unverified. Neither rehearsal changed production.

The following sections retain chronological receipts. Older pending/interface statements describe their checkpoint and are superseded by later dated results; they are not the current feature inventory.

## Restored-copy checkpoint before deployment

Code `8683723`, schema 25: `Ran 550 tests in 219.753s — OK (skipped=1)` with PostgreSQL enabled. The restored-copy migration and repair completed: 28,809 immutable file versions retained, all 227 oversized legacy records recovered, and 604,690 legacy queue rows retired with their exact original audit rows. Catalog/account signatures remained unchanged. All 28,809 archive locators exist; the final compatible reference manifest independently verifies 32 byte hashes. These are restored-copy results, not new production catalog entries.

The earlier candidate images and full restored-copy counts are recorded in the [populated rehearsal receipt](ingestion-v2-populated-rehearsal.json). That checkpoint preceded the application/schema deployment above. Proven legacy association mapping, remaining source-family/organizer proof, generalized fact handling, throughput/recall, actual browser acceptance and controlled source-cohort cutover still block full release acceptance.

## Implemented

- Additive schema for typed records, resource versions, canonical associations, provenance, execution receipts, processing turns, source/channel identities and migration journals.
- One coalesced fetch per public resource and one reconciliation task per canonical workspace/resource unit. Additional evidence paths do not change the required processing generation.
- Immutable raw and semantic inputs, including A → B → A content reversions and unchanged bytes stored under another archive path.
- Generation and lease checks that reject superseded results. Current results, projection requests and queue acknowledgement commit atomically.
- Durable source, shared-resource and catalog ownership epochs. A paused/replaced owner prevents old workers from starting or committing affected work. Shadow routes cannot write canonical production work.
- Compatibility checks at legacy materialization writes, including document registration and automatic opportunity updates.
- Read-only migration preview and resumable raw-version backfill. Legacy membership alone does not prove ownership, so ambiguous relationships remain unresolved. No legacy archive, account, original observation or job is deleted by this tool.
- Typed HTML/JSON/workbook records retain native identities, literal metadata and surrounding evidence; equal target URLs do not collapse separate rows. Typed records cannot enter the legacy document traversal path.
- URL permissions preserve path segments and shared-platform query discriminators through HTTP redirects, sessions and browser navigation. Scoped browser calls require acknowledgement from the updated worker; an older browser image cannot silently ignore the grants.
- Durable inspection budgets survive unchanged rediscovery. Stable registry channels retain recipe aliases; changing the reader revision preserves previous evidence and coverage rather than resetting subscriptions.
- Reader readiness and connected listing coverage are stored separately from authority. Coverage requires an uninterrupted receipt chain from the initial partition; a terminal last page alone cannot certify it. Edition indexing is a separate stage and is not inferred from listing completion.
- An internal deterministic directory verifier reparses immutable archived records before approving an explicitly identified institution and jurisdiction. Seed trust, a readable document, a model answer, or a directory link alone cannot establish a gazette/organizer relationship. Typed authority-directory admissions now invoke this verifier in the local v2 workflow; production activation remains gated.

The APIs above are internal Python/database boundaries. They have no new browser interface. Production dispatch/consumption of the full v2 workflow depends on the subsequent releases; configuring a route to `v2` is not sufficient to operate the new crawler.

The existing source editor now accepts the explicit organizer role; its frontend tests/build/typecheck passed. It does not yet display the new coverage, inspection or independent reader states.

## Verification

The focused run used the existing runtime dependencies, PostgreSQL 16 in an isolated local Docker network and temporary SQLite databases. No production database or GPU service was used.

Command inside the prepared runtime, with `PYTHONPATH=backend:backend/tests` and a separate `DENTRO_TEST_DATABASE_URL`:

```sh
python -m unittest test_ingestion_contracts test_ingestion_fetch test_ingestion_migrate test_platform_postgres test_catalog_projection_postgres test_durable_workers test_fetch_recovery -v
```

Observed output:

```text
Ran 98 tests in 27.786s

OK
```

These include real PostgreSQL concurrent registration and refresh-between-start-and-commit tests, 10,000 provenance edges requiring one association/job, 100 revisions coalescing into one outstanding task, lease reclamation, database rollback before commit and failed-generation retry exhaustion.

The CLI was also rehearsed separately: [preview/pause/apply/repeat receipt](ingestion-r1-cli.json). [Query plans](ingestion-r1-query-plans.json) cover pending subjects, dirty associations and the keyset migration cursor. The plans use a small isolated fixture; they are not a production throughput benchmark. PostgreSQL chose a sequential resource scan for the tiny migration fixture, while the dirty-association lookup used its index. None of these queries loads the observation corpus.

Broad backend comparison in the same rebuilt image:

```text
Baseline 333a37a: Ran 952 tests in 266.372s
FAILED (failures=3, errors=57, skipped=176)

Candidate: Ran 991 tests in 287.217s
FAILED (failures=3, errors=57, skipped=197)
```

The failing test-ID sets were identical: [baseline comparison](ingestion-r1-baseline.json). The existing errors comprise 50 missing reference-registry fixture errors, six invalid resource-provenance URL errors and one lifecycle HTTP 409; the three assertion failures also existed in the baseline. This broad run preceded the last additional contract assertions and fetch helper tests; the focused 98-test run includes them. The broad suite is **not green**, and its PostgreSQL skips are not counted as concurrency verification.

`git diff --check` and Python compilation passed. No dependency declaration was changed. The runtime image was rebuilt from the existing Dockerfile because the old local image lacked its declared Poppler/Tesseract executables.

### Partial R2 verification

At commits `746de66`, `37c9da5`, `a3e6c61` and `0829617`, the isolated runtime observed:

```text
Collector suite: Ran 316 tests in 2.922s — OK
Contracts and PostgreSQL suites: Ran 132 tests in 38.878s — OK
Transport/browser-boundary subset: Ran 51 tests in 4.691s — OK
Backend suite: Ran 1045 tests in 287.424s
FAILED (failures=3, errors=57, skipped=222)
Frontend: 47 tests passed; production build and TypeScript checks passed
```

The broad backend's 60 failing test IDs match the reproduced baseline. PostgreSQL concurrency verification comes from the separate 132-test command, with `DENTRO_TEST_DATABASE_URL` configured, not from the broad suite's skipped cases. The browser subset tests the client/server permission boundary and intercepted requests; it is **not** an actual Chromium or product UI smoke receipt. The test image predates these commits and tests bind-mount the current source; no deployable image for these commits is claimed.

The 132-test command uses `test_ingestion_contracts`, `test_ingestion_fetch`, `test_ingestion_migrate`, `test_ingestion_discovery`, `test_ingestion_registry`, `test_ingestion_authority`, `test_platform_postgres`, `test_catalog_projection_postgres`, `test_durable_workers` and `test_fetch_recovery`. Concrete new assertions include:

| Acceptance scope | Executable assertions | Gate state |
| --- | --- | --- |
| SRC-04 | `AuthorityAssertions.test_archived_explicit_identity_and_scope_approve_without_model`, `test_seeded_parent_is_not_automatic_approval`, `test_revoked_parent_invalidates_acquisition_authority`, `test_rejection_is_not_automatically_overwritten` | Deterministic verifier passes on SQLite and PostgreSQL; full discovery dispatch remains pending |
| SRC-05 | `PublisherNamespaceTest`, `SourceTransportTest.test_scoped_redirect_cannot_enter_a_sibling_institution_or_tenant`, `BrowserFallbackTest.test_browser_intercepts_sibling_documents_and_xhr_before_network` | Parser/HTTP/browser boundary assertions pass; live browser audit pending |
| ENUM-01/02 | `TypedListingTest`, `StructuredRecordTest`, `DiscoveryAssertions.test_source_run_persists_typed_records_without_old_attachment_jobs` | Typed admission and metadata assertions pass; integrated directory-to-catalog chain pending |
| ENUM-03/04 | `RegistryAssertions.test_coverage_requires_connected_receipts_from_the_first_page`, `test_unproven_end_is_blocked_and_not_lost_by_a_later_terminal_page`, `TypedListingTest.test_ignored_daily_date_filter_retains_a_gap_without_advancing_the_day` | Narrow connected-listing assertions pass; source-family completeness gate pending |
| ENUM-06 | `DiscoveryAssertions.test_unchanged_record_keeps_its_spent_inspection_budget`, `test_changed_semantic_input_has_a_new_budget_and_history` | Durable counters pass on SQLite and PostgreSQL; bounded inspection consumer pending |
| MIG-02 | `RegistryAssertions.test_reader_change_preserves_channel_aliases_and_old_coverage` | Channel/recipe alias assertion passes; association consolidation and full migration gate pending |

These are partial acceptance mappings, not a claim that the entire ID or release passed. No live source coverage or nationwide completeness was established.

### Bounded gazette indexing and partial R3 verification

Commit `9de1793` added native PDF indexing in finite page batches. The focused indexing/reader run reported `Ran 109 tests in 43.639s — OK`; the collector suite reported `Ran 318 tests in 2.969s — OK`. Actual Poppler/Pypdf fixtures cover an act after page eight, cross-batch boundaries, two issuers, unreadable pages, undated editions, masthead date recovery and reuse of extracted public pages. A preview never proves complete indexing. Durable fair CPU admissions and production dispatch are still pending.

The subsequent identity and ownership run, with real PostgreSQL enabled, reported:

```text
python -m unittest test_ingestion_admission test_ingestion_merge test_ingestion_contracts test_ingestion_fetch test_ingestion_gazette test_ingestion_discovery test_ingestion_authority -v
Ran 160 tests in 55.248s
OK

python -m unittest discover -s tests -v
Ran 318 tests in 4.059s
OK
```

The additive schema is version 6. Tests use bind-mounted source in the existing test runtime; there is no rebuilt deployable image or production activation. One preceding run exhausted the disposable PostgreSQL container's temporary storage after repeated independent schemas accumulated. That run failed with 25 `DiskFull` errors and is not a pass. Restarting only that disposable container restored its empty test database; the 160-test command above then passed without skips.

| Acceptance scope | Executable assertions | Gate state |
| --- | --- | --- |
| PROC-01/03 | `GazetteAssertions.test_act_after_page_eight_is_found_without_whole_edition_workspace`, `test_act_boundary_continues_across_page_batch_turns`, `test_same_public_bytes_reuse_page_cache_in_another_partition` | Actual bounded native extraction and page-cache reuse pass; controlled CPU-slot integration remains pending |
| ID-01/02 | `AdmissionAssertions.test_distinct_editions_sharing_url_are_not_merged`, `test_later_identity_confirmation_keeps_alias_and_merges_the_provisional_duplicate`, `test_one_record_with_a_new_literal_edition_does_not_overwrite_its_previous_edition` | Literal identity, opaque IDs and alias behavior pass; authorization allocation and full canaries remain pending |
| ID-04 / QUEUE-01 | `AdmissionAssertions.test_exact_document_field_inventories_and_schedules_one_shared_download`, `test_independent_equivalent_proofs_do_not_increment_reconciliation_generation` | Explicit mapped links create inventory and one shared fetch; extra proofs add provenance without another reconciliation generation |
| ID-05 | `GazetteAssertions.test_two_acts_share_bytes_but_create_separate_owned_units_and_workspaces` | Two acts share extracted bytes while retaining separate workspaces, units and permissions |
| QUEUE-07/10 | `MergeAssertions` in `test_ingestion_merge.py`; `AdmissionAssertions.test_cached_bytes_do_not_authorize_an_unproven_concurso`, `test_authority_revoked_during_extraction_fences_fact_commit` | Alias/permission storage assertions pass on SQLite and PostgreSQL, including an independent connection paused before merge; full consumer integration remains pending |

Typed admissions bind the original observation ledger; gazette CPU indexing is not recorded as a new successful publisher check. Generic roles remain preliminary rather than being rejected before annex processing. Unknown issuers remain unknown, a new amendment cannot refresh an old original-publication date, and rediscovery preserves established facts. Admission, proved inventory, required fetch/apply work and acknowledgement commit together. Internal Python boundaries have no new browser surface yet.

The strongest identity alternative was redirecting workspace IDs without consolidating their executable associations. It was rejected because old leased jobs could still apply duplicate results. The strongest ownership alternative was treating every admitted page's outgoing links as its documents. It was rejected because shared listings can link unrelated concursos; only positive relationships enter automatic inventory.

### Scoped lifecycle and authorization policy

The local command `python -m unittest test_ingestion_admission test_ingestion_lifecycle test_ingestion_events test_ingestion_merge -v`, with PostgreSQL enabled, reported `Ran 76 tests in 19.718s — OK` before the additional same-page event-scope assertion. The subsequent pure lifecycle/event subset reported `Ran 21 tests in 0.010s — OK` and includes that assertion. These are internal service policies; production consumers and API/UI integration remain pending.

`IngestionLifecycleTest` covers unknown eligibility, future/open/closed registration, role/block terminal scopes, explicit reopening, conflicting events, original-publication age and unknown authorization roles. `IngestionEventsTest` exercises operative versus future/registration homologation, unknown scopes, separate role events on one page and exact physical-page hashes. `AdmissionAssertions.test_one_authorization_links_two_explicit_editions_without_merging_them` and `test_only_explicit_full_allocation_suppresses_the_standalone_authorization` retain literal references, keep unallocated scope unknown, reject a bare statutory mention and require an explicit full-allocation statement before suppressing the authorization. These partially cover ID-03/08/09 and CAT-01; they do not establish the integrated release gate.

The strongest alternative was using a whole-page lifecycle flag for every role. It was rejected because one page can homologate one role while opening another; event passages and their applicable scopes must stay separate.

### R4 physical CPU admission primitives

Schema version 7 adds a durable fair sequence and one sponsor per executing shared input. Initial policy is validated at admission: two occupied turns, one turn per subject, at most eight native pages or two layout/OCR pages, a 30-second preview and a 120-second stage deadline. Expired leases do not release occupied slots. An independent Linux supervisor watches the worker's private liveness pipe, database/route ownership and a fixed deadline, kills and reaps owned descendants, and retains a private exit receipt before slot release. No GPU service or host runtime configuration changed.

The local command `python -m unittest test_ingestion_admission_pool test_ingestion_pdf -v`, with PostgreSQL enabled, reported `Ran 37 tests in 19.322s — OK`. Two subsequent SQLite/PostgreSQL alias-cleanup assertions reported `Ran 2 tests in 0.796s — OK`. A preceding combined pool/contracts/fetch/merge/gazette/PDF run reported `Ran 127 tests in 51.981s — OK`; it preceded the final startup-recovery assertions. These primitives are not connected to production dispatch yet.

`AdmissionPoolAssertions` tests round-robin service, simultaneous connections, unique physical slots, one supervisor launch per turn, shared-input waiters, fixed batch sizes, actual nine-page PDF reading, hard deadlines, escaped helper sessions, worker SIGKILL, lease replacement and startup recovery. The SQLite-only `test_database_outage_stops_cpu_and_recovers_exit_receipt_before_reusing_slot` removes access to the disposable database while CPU work is alive, verifies process termination, and then recovers the private receipt. A never-claimed launch can be fenced transactionally; a claimed launch without exit evidence remains occupied. Alias cleanup cannot revive a redirected scheduling subject.

These partially cover PROC-03/04/05 and QUEUE-12. Remaining R4 work includes production consumers, all controlled layout/OCR stages, historical partition frontiers, incremental link scans and integrated recovery. The strongest alternative was relying on container CPU limits and expiring leases alone. It was rejected because CPU limits do not stop an orphaned process, and lease expiry does not prove physical termination.

Commit `23e81e4` also removes legacy listing-cache reuse from typed refreshes without resetting unfinished cursors. Its collector command reported `Ran 319 tests in 3.182s — OK`.

The broad backend run after the R3 changes reported `Ran 1163 tests in 344.928s — FAILED (failures=3, errors=57, skipped=268)`. Its 60 failing test IDs exactly match the reproduced baseline, with no new failures; PostgreSQL passes above come from explicitly configured isolated runs, not those skips. This broad run predates the CPU-admission primitives and is not a full R4 regression receipt.

### R4 supervised CPU consumers

The new worker modes `ingestion-download`, `ingestion-cpu` and `ingestion-layout` dispatch owned downloads, materialization, finite PDF stages and gazette indexing. No Compose service or ownership route was activated. CPU subprocesses explicitly disable CUDA and the agent before importing extraction runtimes. The layout mode requires the existing Docling CPU image; this session has not built or executed that image.

The focused command `python -m unittest test_ingestion_extraction test_ingestion_admission_pool test_ingestion_contracts test_ingestion_pdf -v`, with disposable PostgreSQL enabled, reported:

```text
Ran 102 tests in 46.643s
OK
```

The controlled gazette command `python -m unittest test_ingestion_gazette_cpu test_ingestion_gazette -v`, also with PostgreSQL enabled, reported:

```text
Ran 34 tests in 15.455s
OK
```

Actual Poppler and Tesseract executions run inside the independent supervisor. Assertions cover a one-page preview followed by eight native pages, reuse across associations, lower persisted page limits, no-progress retry exhaustion, atomic worker acknowledgement, numeric preservation during repair, and checkpointing a complete streamed page before deadline termination. An earlier artificial one-second preview deadline intermittently expired during supervisor startup before the fixture printed a page; that run failed and is not a pass. The partial-progress fixture now grants three seconds so it tests a stalled extraction after a complete packet, rather than startup timing.

Each retained batch commits its page cache and durable continuation together. A partial batch does not advance the association's applied generation. Layout and OCR target rejected pages; unresolved pages after CPU stages wait with `waiting_agent_verification` and cannot start an agent. HTML and version-specific isolated-act reconciliation remain explicitly waiting for their own handlers rather than processing the whole gazette as a concurso.

Gazette consumers acquire admission before spending unknown-date inspection budget. Fully cached batches fence the supervisor launch gate before releasing an unlaunched slot, including after business acknowledgement. Extraction consumers acquire domain rows before admission's job-row lock, preserving the documented lock order. Historical frontiers, integrated discovery/projection and release canaries remain outstanding.

The strongest alternative was completing a whole PDF before acknowledging its association task. It was rejected because a large or damaged file would reserve capacity and obscure useful partial progress. These changes remain local and do not verify GPU execution or full R4/R5 acceptance.

### R4 historical source frontiers

Schema version 9 retains explicit current/historical edition lanes and a source frontier. Only one historical edition in one partition per source can have a new runnable handoff; a disposed edition advances within the same partition before another partition starts. Current editions bypass that historical restriction. A persisted repair cursor rotates across source batches instead of repeatedly inspecting only the first sources. The existing dispatcher calls this bounded repair; absent v2 routes cannot activate it.

The PostgreSQL-enabled command `python -m unittest test_ingestion_history_frontier test_ingestion_gazette_cpu test_ingestion_gazette test_durable_workers -v` reported `Ran 58 tests in 26.642s — OK`. The additional frontier cursor assertions, run with `python -m unittest test_ingestion_history_frontier -v`, reported `Ran 9 tests in 3.186s — OK` and include concurrent PostgreSQL scheduling. These receipts establish local scheduling behavior, not live historical coverage.

The strongest alternative was making every historical edition a ready fair-scheduler subject. It was rejected because a large archive would dominate the ready-subject denominator even with two physical slots. Existing edition registrations default to the current lane for compatibility; the new historical discovery producer must declare its lane explicitly.

### Public archive reader compatibility

The public readers now use one archive-key validator matching the existing writer's accepted source prefix (`A–Z`, `a–z`, digits, underscores and hyphens, maximum 128 characters). Digest validation, size limits and the public/private filesystem boundary remain enforced. This repairs valid existing archive aliases rather than broadening network authority.

The PostgreSQL-enabled command `python -m unittest test_ingestion_archive test_ingestion_authority test_ingestion_contracts test_ingestion_extraction -v` reported `Ran 86 tests in 37.304s — OK`. It includes actual uppercase/hyphenated PDF aliases, private-partition symlink rejection, malformed keys, oversized reads and digest mismatches. The strongest alternative was renaming retained archives; it was rejected because it would unnecessarily alter existing evidence locators and still leave inconsistent validators.

### Scoped listing consumers and candidate handoffs

Schema version 10 stores independent current and historical listing requests. `request_listing` accepts a selected registry-backed source and records refresh generations; `enumerate_listing` reads one typed page with document downloading disabled. Original observations, record revisions, coverage receipts, candidate jobs and the listing continuation commit atomically. Concurrent force requests retain one newer outstanding generation. The worker supports `ingestion-listing` and `ingestion-admission`; the ordinary source dispatcher has not been switched to these modes.

The PostgreSQL-enabled command `python -m unittest test_ingestion_listing test_ingestion_admission test_ingestion_downloads -v` reported `Ran 68 tests in 26.147s — OK`. It covers actual reader parsing with HTTP mocked at the network boundary, acquisition of non-IT candidates, a database constraint failure rolling back both ledger and handoff, listing-to-admission-to-download scheduling, an unresolved inspection handoff, and record revision replacement while an old admission lease is running. After the channel-lock ordering adjustment, `python -m unittest test_ingestion_listing test_ingestion_registry test_ingestion_authority -v` reported `Ran 42 tests in 25.759s — OK` with PostgreSQL enabled.

Unresolved candidates keep a stable `ingestion_inspection` handoff. That consumer, generic contest-page document inventory, gazette edition acquisition before workspace creation, and full projection integration remain incomplete. No new source is auto-approved, and no production owner is activated by these additions.

The strongest alternative was acknowledging a source run and scheduling candidates afterward. It was rejected because interruption between those writes could leave observed concursos without any processing task. Listing completion still describes only its declared source/window, not nationwide coverage.

### CPU layout smoke and resumed regression

The existing `deploy/document-worker.Dockerfile` built locally with the prepared base runtime, without changing dependency declarations. Image `dentro-ingestion-v2-cpu:test` has digest `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550` and Docker-reported size 1,900,769,552 bytes on this Mac's architecture. Layout/table models are in the local disposable `dentro-ingestion-v2-models` volume; no bare-metal files or services changed.

With networking disabled, no GPU devices, two CPUs and four GiB RAM, the command `python -m unittest test_ingestion_extraction.CpuLayoutConsumerTest test_layout_text.LayoutExtractionTest.test_real_table_diagnostics_do_not_corrupt_subprocess_json -v` reported:

```text
Ran 2 tests in 31.450s
OK
```

The real consumer processed three pages in two-page/one-page supervised turns, overrode inherited CUDA layout configuration to CPU, retained layout coordinates and reached the applied generation. The separate official-document fixture recovered actual tables without contaminating the JSON protocol. This verifies CPU execution only, not GPU behavior or bare-metal throughput.

CPU failures now emit bounded machine-readable dependency/engine codes rather than private paths or third-party diagnostics. Complete page packets preceding a failure remain checkpointable. The PostgreSQL-enabled command `python -m unittest test_ingestion_pdf test_ingestion_extraction test_ingestion_gazette_cpu -v` reported `Ran 36 tests in 24.795s — OK (skipped=1)`; its skipped Docling consumer is exercised separately by the image smoke above.

The resumed collector command reported `Ran 319 tests in 2.967s — OK`. The broad backend command reported `Ran 1262 tests in 369.803s — FAILED (failures=3, errors=57, skipped=316)`. Its 60 failing IDs exactly match the recorded baseline, with no introduced or missing failing IDs. That broad invocation began before the final packet-error changes; their focused command above covers the final packet code. These are regression receipts, not full specification acceptance.

The strongest failure-handling alternative was retaining raw subprocess stderr as the public reason. It was rejected because third-party diagnostics can expose local paths and are not a stable dependency contract.

### Gazette acquisition before concurso admission

Schema version 11 retains exact edition acquisition requests independently of concurso ownership. A verified gazette listing can now request shared public bytes without creating a concurso workspace. The download rechecks the publisher, reader, record revision and exact URL before storing bytes. Materialization registers and schedules the finite index; indexed acts atomically receive their own admission handoffs. Known editions outside the five-year window are retained as metadata without downloading them.

The PostgreSQL-enabled command `python -m unittest test_ingestion_edition_acquisition test_ingestion_gazette test_ingestion_discovery test_ingestion_history_frontier test_ingestion_downloads test_ingestion_listing -v` reported:

```text
Ran 84 tests in 34.589s
OK
```

The integration traverses the actual queue dispatch path from an official listing record through download, materialization, native extraction, act isolation and candidate admission, with only external HTTP bytes mocked. It proves that the entire edition is not assigned to a concurso and that revocation before download prevents network access. It is an archived fixture receipt, not a live coverage canary or catalog projection gate.

Gazette checkpoints now prelock the complete derived-record set before shared resource and job rows. The PostgreSQL test `test_reindex_waits_for_candidate_records_before_locking_shared_bytes` holds a candidate record through an independent connection, observes the waiting index transaction, and acquires the resource with `FOR UPDATE NOWAIT`; the index then completes after the candidate transaction releases its locks. This guards against an index/admission deadlock. Indexed candidate jobs are produced directly by the checkpoint, rather than inserted manually by the tests.

The strongest alternative was inventing a temporary concurso workspace to download an edition. It was rejected because a shared edition can contain many institutions and unrelated acts. Generic contest-page inspection, HTML/unit reconciliation and full projection/cutover remain pending; no source dispatcher or production route has been activated.

### Listing refresh cycles retain unfinished pagination

Schema contract version 12 pins each active listing cycle's input and generation separately from newer refresh demands. A forced update arriving on page one cannot reset the unfinished pass or let its final page claim the newer refresh completed. The first pass reaches its disposition, then one latest-required cycle starts from its own frozen window. Reader/owner changes and explicit recovery of failed cycles restart with a compatible cursor; an unchanged pending pass keeps its cursor.

The PostgreSQL-enabled command `python -m unittest test_ingestion_listing test_ingestion_edition_acquisition -v` reported `Ran 22 tests in 7.220s — OK`. The paginated fixture forces an update during page one, verifies page two is next, then requires a separate full pass before applying the newer generation. Compatible migration of older listing request payloads is still an explicit activation requirement; missing cycle metadata cannot silently claim completion.

The strongest alternative was replacing the cursor whenever a user requests freshness. It was rejected because repeated requests could indefinitely prevent later listing pages from being searched.

### Interrupted jobs cannot block the ready queue

Fenced preparation and interrupted completion now leave an unchanged scheduling subject waiting for revalidation rather than ready without runnable work. Exhausted gazette indexes become failed subjects; delayed retries wait outside the ready order until a consumer claims their due job. Physical receipt recovery also requires a subsequent consumer to revalidate work before making it ready again. This changes scheduling metadata, not source authority or canonical facts.

CPU output after a failed renewal/ownership check cannot enter the page cache, even if the database becomes reachable before the old queue lease expires. Deadline expiration is distinguished from database/lease failure at the supervisor's boundary, avoiding an inconsistent reason when those checks meet the same fixed deadline.

The PostgreSQL-enabled command `python -m unittest test_ingestion_extraction test_ingestion_gazette_cpu test_ingestion_admission_pool -v` reported `Ran 66 tests in 44.996s — OK (skipped=1)`. The one skip is the separately verified Docling-image consumer. New assertions revoke a publisher between physical exit and result commit, successfully admit an unrelated source afterward, exhaust a gazette's retries without leaving it ready, and inject an actual renewal I/O failure while a child has printed a complete page. That interrupted page is not committed.

The strongest alternative was releasing the physical slot and unconditionally restoring ready state. It was rejected because a cancelled, delayed or exhausted job could then occupy the oldest scheduling position and block unrelated CPU work.

### Version-specific act reconciliation

Schema version 13 stores page/line references for an owned act instead of duplicating the shared edition text. Reconciliation checkpoints at most eight ranges from accepted native pages per delivery, verifies physical-page text hashes and explicit start/end lines, and applies the association only after all owned ranges are recorded. It performs no PDF extraction, model execution or GPU work. The internal evidence reader is bounded to eight pages and rechecks current permission, generation and resource digest before resolving the ranges.

The PostgreSQL-enabled command `python -m unittest test_ingestion_units test_ingestion_edition_acquisition test_ingestion_gazette -v` reported `Ran 43 tests in 21.003s — OK`. Assertions cover two concursos sharing one physical page without exposing each other's lines, an act spanning nine pages with an unapplied first checkpoint, changed page text requiring locator requalification, a mismatched resource digest and publisher revocation after caching.

The strongest alternative was exposing every cached page of the edition to each admitted act. It was rejected because identical downloaded bytes do not grant one concurso access to neighbouring acts. These boundaries are backend-only; the v2 browser/chat integration is still pending.

### Combined ingestion regression

Before the HTML projection changes, `python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -v`, with disposable PostgreSQL enabled, reported:

```text
Ran 333 tests in 122.569s
OK (skipped=1)
```

The single skip requires the separate CPU Docling image and models; that consumer passed the offline image smoke recorded above. PostgreSQL cases were configured and executed. The database was recreated by restarting only the disposable tmpfs test container after confirming no test consumers remained; no application database was reset.

### Declared HTML semantics and reconciliation

Schema version 14 tracks semantic materialization requirements independently of raw revisions. Owned HTML downloads can now compute an immutable projection from a declared, unique document body. Outside-body navigation changes retain new raw evidence without repeating reconciliation; changed dates, tables, issuer content, meaningful link/query order or projection policy create a new semantic requirement. Empty, missing or ambiguous body selectors fail rather than looking unchanged. Unconfigured HTML remains a conservative raw input and waits for a declared reader.

Publication headers and footers inside the declared body remain content: they can contain the issuer or legal publication date. Visible text preserves inline numeric fragments and table boundaries. Links remain ordered evidence; this projection does not grant ownership of or fetch its outgoing targets. Positive contest-container inspection and incremental child admission remain separate pending work.

The PostgreSQL-enabled command `python -m unittest test_ingestion_html test_ingestion_downloads test_ingestion_fetch -v` reported `Ran 27 tests in 10.219s — OK` before the final aligned semantic/handoff lock order. Its final rerun reported `Ran 27 tests in 9.999s — OK`. The tests include a semantic policy change with identical raw bytes, ensuring that an already-applied raw revision cannot suppress a genuinely new reconciliation requirement.

The strongest alternative was stripping guessed volatile fields from the entire HTML page. It was rejected because dates, signed links and identifiers can be legally relevant. The new normalization uses an explicit body boundary, retains unknown attributes conservatively, and never broadens network authority.

## Automatic CPU turn recovery

The CPU and layout worker loops now check persisted exit receipts at startup and every 30 seconds. Recovery waits until the fixed turn deadline and termination grace have elapsed and the original job lease is no longer live. A receipt only releases a slot after physical exit is confirmed; missing evidence stays occupied. This prevents a cleanup sweep from interrupting a worker that has finished its child process but is still committing results. Workers must share the same `DENTRO_DATA_DIR` for filesystem receipts; database-persisted receipts remain usable without that file.

The PostgreSQL-enabled command `python -m unittest test_ingestion_admission_pool -v` reported `Ran 38 tests in 21.045s — OK`. It exercised startup recovery through the actual CPU worker, live-lease and acknowledged-job races, and SQLite/PostgreSQL admission behavior. The strongest alternative was reclaiming immediately after every confirmed child exit; it was rejected because the worker may still be committing its result.

## Selected-source scheduler integration

The ordinary scheduler now requests both current and historical typed listings for selected sources whose individual route is explicitly owned by v2. A current user refresh is pinned to the current listing cycle; a newer request during a running cycle remains pending for the following cycle. Source authority, reader readiness and the shared-resource route are checked by the listing request. A blocked source retains its reason in `ingestion_dispatch_blocks`; there is no browser interface for that table yet. Legacy sources continue on their existing route. No route is activated by the scheduler.

Schema version 15 adds the dispatch-block table. The PostgreSQL-enabled command `python -m unittest test_durable_workers test_ingestion_listing test_ingestion_contracts -v` reported `Ran 80 tests in 29.527s — OK`. Tests exercise actual scheduler dispatch, forced refresh while a listing runs, and a reader that becomes unready and later recovers. The strongest alternative was silently dispatching legacy collection for an unready v2 source; it was rejected because that could bypass the v2 ownership and evidence boundaries.

## Resource freshness floor

Shared resource requests now retain a newer freshness floor while a fetch is pending. If the older fetch is already running, one newer check remains queued; if no fetch has started, both demands coalesce into one check.

The PostgreSQL-enabled command `python -m unittest test_ingestion_fetch test_ingestion_downloads test_ingestion_html -v` reported `Ran 31 tests in 13.148s — OK`. The strongest alternative was treating any pending fetch as sufficient; it was rejected because a response started before the newer request cannot prove it satisfies that request.

## Account-scoped blocked-source visibility

The account research-status API now returns scheduler blockers only for the account's selected sources. The regional settings screen names each affected official source and explains in Portuguese whether its reader, authority, registry connection or collection route is blocking collection. It does not claim those sources were searched or ask the user to repair the crawler. This is a narrow source-status view; the complete v2 coverage and processing dashboard remains unfinished.

The backend command `python -m unittest test_research_workflow test_ingestion_listing -v` reported `Ran 32 tests in 11.281s — OK`, including account-isolation coverage and PostgreSQL listing fixtures. `npm test` reported `# pass 48` and `# fail 0`; `npm run build` reported `✓ built in 124ms`. These are local tests and build results, not browser evidence or deployment. The strongest alternative was exposing raw internal error strings; it was rejected because they do not explain the problem clearly and can expose implementation details.

A later route-state correction makes paused and shadow sources visible as paused, and prevents stale v2 blockers from appearing after a source returns to the legacy route. The same backend command reported `Ran 32 tests in 12.500s — OK` after this change.

## First bounded candidate inspection

Unresolved records now have an initial inspection consumer. For a verified institution source with a declared HTML content selector, it fetches only the literal page linked by the record, reserves a persistent page budget, archives the bytes, and hands parsing to a supervised CPU turn. It advances a candidate only when the declared body contains one heading that explicitly identifies one concurso and one edital number. It retains the page digest and selector as identity evidence. A missing selector, generic heading, conflicting editais or unreadable page remains `inspection_incomplete`; it is not excluded as irrelevant. A newer record revision retains a new admission handoff, and revoked readers fence in-flight work.

Schema version 16 adds inspection evidence. The PostgreSQL-enabled command `python -m unittest test_ingestion_inspection test_ingestion_admission test_ingestion_discovery test_ingestion_listing -v` reported `Ran 86 tests in 30.155s — OK`. This is deliberately only the first inspection path: PDFs, organizer pages, ambiguous acts, multi-step inspection, outgoing document ownership, and explicit recovery of incomplete inspections still need implementation. The strongest alternative was admitting any page mentioning a concurso; it was rejected because a generic index can mention multiple unrelated editais.

## Preliminary identity visibility

The preliminary view no longer treats a shared gazette or document URL as proof that a v2 workspace is the same concurso as a catalog item. It hides a v2 workspace only for the same internal ID or a matching evidenced institution ID and edital number. Until full legacy identity migration exists, this deliberately permits some duplicate preliminary cards rather than hiding a different concurso. V2 admissions now identify an unconfirmed institution explicitly, and the browser accepts a null institution and labels it as unknown.

The PostgreSQL-enabled command `python -m unittest test_contest_workspaces test_ingestion_admission test_ingestion_inspection -v` reported `Ran 113 tests in 40.864s — OK`. `npm test` reported `# tests 49`, `# pass 49`, `# fail 0`; `npm run build` reported `✓ built in 115ms`. These are local test and build results, not browser or deployment acceptance evidence. The strongest alternative was matching by the shared official URL or institution name; it was rejected because one gazette edition can contain several institutions and concursos.

## Shared fetch route recovery

When a shared fetch loses its source route, the worker now checks a bounded set of current document grants and gazette-edition proofs. It can requeue the same resource under a different verified source route or updated route epoch without accepting the fenced result. With no current proof, it cancels that execution; it does not download using an unverified alternative. This does not yet provide an exhaustive repair scan beyond the first 32 grants and 32 edition proofs or repair resource-materialization handoffs.

The PostgreSQL-enabled command `python -m unittest test_ingestion_downloads test_ingestion_fetch test_ingestion_contracts -v` reported `Ran 71 tests in 26.214s — OK`. The tests cover two source routes sharing bytes and the absence of any valid alternative. The strongest alternative was to reuse the old route or retry the original URL without qualification; it was rejected because another concurso's cached file does not establish permission for the current source.

## Refreshing existing current-concurso files

Schema version 17 adds a resumable source scan after a successful current listing cycle. Each delivery checks at most 16 distinct resources and revalidates their current source-qualified grants. A forced listing requests a fresh check even if a document URL did not change. Finalized or excluded workspaces do not request another deep download. Receipts make a replay of the same resource and generation idempotent; newer source refreshes retain one later scan. Missing handoffs are repaired only for selected sources, and exhausted jobs are not revived by routine repair.

An unavailable permission or a full 32-proof batch without a current eligible proof is recorded in `ingestion_resource_refresh_gaps`. These gaps do not yet have an automatic continuation through further proofs. This scan handles concurso-owned resource grants, not historical gazette edition files. It schedules file checks; completing the source listing does not mean all resulting downloads or extraction have finished.

The PostgreSQL-enabled command `python -m unittest test_ingestion_resource_refresh test_ingestion_listing test_ingestion_fetch test_durable_workers -v` reported `Ran 65 tests in 30.237s — OK`. Fixtures cover actual listing-to-refresh handoff, sixteen-resource pagination, replay, coalescing, source revocation and finalized records. The strongest alternative was forcing every historical gazette and attachment to download after each listing; it was rejected because it repeats unrelated and closed-contest work without improving current-contest evidence.

Before this latest change, the combined ingestion suite reported `Ran 371 tests in 147.554s — OK (skipped=1)`. The skipped CPU Docling fixture was verified separately in its dedicated CPU image.

## Account-scoped incomplete-work details

The account research-status API and regional settings now expose separate counts and bounded examples of incomplete candidate inspections and document refresh permission gaps. Each example identifies the selected source, official link, last check and plain-language reason; the interface describes these as technical work rather than successful coverage. Results are restricted to the account's currently selected v2, paused or shadow sources. Up to 20 examples of each type are displayed, while the totals include all matching items.

The PostgreSQL-enabled command `python -m unittest test_research_workflow test_ingestion_listing test_ingestion_resource_refresh -v` reported `Ran 53 tests in 24.612s — OK`. `npm test` reported `# tests 50`, `# pass 50`, `# fail 0`; `npm run build` reported `✓ built in 129ms`. A combined ingestion run after the resource-refresh changes reported `Ran 389 tests in 167.240s — OK (skipped=1)`. The strongest alternative was hiding unresolved records after the inspection budget ended; it was rejected because the user would have no indication that an official source remains incomplete.

## Owned stored-text reader

The backend can now read at most eight physical PDF pages at a time from an exact, currently authorized v2 workspace association. It returns only accepted cached page text and reports whether the document is complete. For isolated gazette acts, it returns only the committed line ranges for that act; a neighbouring act on the same page remains inaccessible. Validated scoped HTML is also readable. Unqualified fixture/migration associations and revoked ownership are rejected. The reader itself requires its caller to enforce the account's geographic scope.

The PostgreSQL-enabled command `python -m unittest test_ingestion_workspace_text test_ingestion_units test_ingestion_html -v` reported `Ran 21 tests in 10.151s — OK`. It covered partial and complete PDFs, scoped HTML, shared-page isolation, revoked authority and unqualified inputs. The strongest alternative was reading the entire shared PDF by digest; it was rejected because an edition can contain unrelated publications and institutions.

## Preliminary workspace chat

The existing chat API and preliminary detail screen now support v2 workspaces using their authorized stored text and verified inspection pages. The user can also select their own processed study PDFs. Preliminary profile analysis remains disabled. Context is bounded to 16 official documents, 64 accepted pages or empty page windows, and 500,000 characters; the response warns that the concurso is still under verification and when content is incomplete or exceeds those bounds. The API checks account geography, verifies the official identity evidence, and rejects a response if the scope, identity, permission or cited text changes during inference. The existing agent-enabled switch still prevents model calls when AI is paused.

The PostgreSQL-enabled command `python -m unittest test_ingestion_workspace_text test_ingestion_inspection test_ingestion_units test_ingestion_html -v` reported `Ran 37 tests in 21.776s — OK`. Tests replace the model call with an I/O-boundary stub and cover cross-account scope, partial text, paused AI, changing geography, metadata and revoked authority. `npm test` reported `# tests 52`, `# pass 52`, `# fail 0`; `npm run build` reported `✓ built in 106ms`. No actual model or GPU was used. This local feature is not deployed, and it is not yet a complete search over every stored page or the final catalog chat integration. The strongest alternative was sending all cached bytes for a shared PDF to the model; it was rejected because it can include another concurso's act.

An additional PostgreSQL-enabled `python -m unittest test_ingestion_workspace_text -v` run reported `Ran 8 tests in 6.974s — OK` after adding explicit checks that the selected account's private PDF is included and another account's PDF is rejected.

## Verified institution container inventory

Schema 19 stores one digest-specific container scan and its literal link dispositions. Admission now requests a bounded inspection for an already identified institution page when a scoped content reader exists; inspected candidates also enter this path. The CPU parser omits navigation containers and retains link text and heading context. A unique matching edition and literal PDF URL are required for ownership. Other website links are ignored, while uncertain PDF relationships stay separate from the owned inventory and are shown in preliminary detail. Sixteen links are attempted per turn, with each link and cursor committed together. Interrupted writes preserve prior progress and do not repeat completed relationships.

Exact storage-file access is supported without granting the storage host as a publisher. Inspection state, reader revision and link evidence are checked again before download and later stored-text access. No file date is inferred from the listing date. The PostgreSQL-enabled container, inspection, admission, download, stored-text and inspection-budget suites reported `Ran 110 tests in 55.724s — OK`. Frontend tests reported `# pass 53`, `# fail 0`; the build reported `✓ built in 114ms`. These are local fixtures and render tests, not live-browser or coverage receipts. An earlier run mixed an already-imported module with in-flight source edits and failed two imports; the stable rerun above passed. No model or GPU was used.

The strongest alternative was to follow every link on the official page. It was rejected because official websites also contain menus, previous editions and unrelated public documents. This first container implementation still requires a configured institution content selector and a unique edital heading. Organizer-only pages, opaque download endpoints without PDF metadata, multi-step containers, unchanged-page refresh, inspected legacy payload migration and integrated coverage canaries remain incomplete. It is not deployed or activated.

## V2 document status in preliminary views

Preliminary file views now read extraction status from current v2 association results and the shared validated page cache, instead of requiring legacy triage/extraction rows. A first-page preview is reported as partial; an applied complete generation is reported as processed. Revoked ownership removes the preview and the processed claim. Isolated units cannot borrow a whole-gazette preview, and several units sharing a URL cannot hide an unfinished unit. V2's smaller-number essential priorities are handled independently of legacy priorities. The PostgreSQL-enabled stored-text and legacy workspace command reported `Ran 67 tests in 29.228s — OK`. This local API change feeds the existing browser status fields; it has not been deployed or verified in a browser.

## Cited page facts, currentness and catalog integration

Schema 20 stores per-association page facts and projection checks. Accepted owned PDF pages now hand off to a CPU-only deterministic fact consumer in batches of eight. It reads the database-owned IT vocabulary and IBGE state directory, recognizes explicit role sections, and retains URL/digest/page citations for roles, regime, workplace and registration events. Generic job names, IT requirements for another job and syllabus references cannot establish an IT role. Facts from isolated gazette acts use only their committed line ranges and preserve both physical-page and unit-text hashes. Previously completed facts are not parsed again for the same association generation/stage/policy.

A selected-source projection consumer revalidates identity, routes, owned inputs and generations before applying currentness. Whole-concurso operative homologation removes the active discovery while retaining its detail/chat access. Queued deep extraction is suppressed; a running child keeps its lease/slot until exit. An explicitly evidenced reopening can release only this lifecycle suppression, preserving retry limits. Unknown facts and bounded aggregation limits remain preliminary, with explicit reasons. Revoking a registry source dirties its linked workspace projections. A prior terminal decision cannot become active just because its old event disappeared from the current input.

Publishing is enabled only when the catalog publication route explicitly belongs to v2. In that isolated fixture, the verified workspace writes compatible opportunity/version/catalog rows and reaches the existing snapshot publisher. The compatibility reader evaluates v2 scoped lifecycle facts directly. Federal matching uses the still-current eligible roles, without borrowing the institution address. Legacy assessments cannot replace v2 opportunity rows. The existing public-document and chat APIs read v2 permitted cached text; an eligible published concurso can use the requesting account's approved private profile. Chat tests replace the model call with a stub; fixture downloads also replace external HTTP. The library explicitly reports partial context, retains evidenced dates and orders available documents with unknown dates last.

The PostgreSQL-enabled ingestion command reported `Ran 447 tests in 176.187s — OK (skipped=1)`. The separate existing CPU Docling image/model smoke reported `Ran 1 test in 17.871s — OK`, with no GPU devices attached. Frontend tests reported `# pass 54`, `# fail 0`; the frontend build reported `✓ built in 114ms`. These receipts verify local fixtures, not a live coverage benchmark, browser acceptance or deployment. The full backend run reported `Ran 1413 tests in 386.577s — FAILED (failures=3, errors=57, skipped=383)`. All 60 failing test identifiers match the recorded pre-existing baseline; none were introduced. Later targeted reader, date and ownership checks are recorded separately below. A read-only live database check confirmed the v2 schema has not been installed there.

The strongest alternative was sending every extracted page to the model. It was rejected because deterministic cited facts can progress without GPU availability, while ambiguous layouts must remain explicitly unresolved. General table/role proposal extraction, reference-policy refresh, historical legal-event reconciliation across overwritten URLs, complete multi-role reopening scenarios, all-document chat retrieval and live official canaries remain required before full acceptance. No production route has been activated.

## Validated reader promotion

The validator now installs a successfully probed typed reader even when the publisher already has a navigation-only recipe. The verified legal namespace and approval state stay unchanged; a pending publisher can acquire technical readiness without becoming approved. Existing channel aliases remain stable. Listing response pages are kept separate from supplemental request receipts so probe bookkeeping cannot mutate the coverage receipt. The PostgreSQL-enabled reader-upgrade, source-registry, source-discovery and source-repair command reported `Ran 60 tests in 25.123s — OK`. An earlier new alias assertion incorrectly assumed persisted definitions included their derived ID; the corrected test resolves that ID through the actual source validator. No live source approval or new inferred reader is claimed by these fixtures.

The strongest alternative was to replace recipes whenever any probe could read a page. It was rejected because navigation readability does not prove typed listing capability, and a technical recipe must not change legal authority.

## V2 publication date contract

V2 catalog registration values now use explicit Brasília timestamps rather than date-only strings that browsers can display on the preceding day. Original publication timestamps are converted to the Brazilian calendar day before the rolling-window comparison. The PostgreSQL-enabled projection, publication-scope, lifecycle and existing catalog command reported `Ran 39 tests in 11.781s — OK`. This includes a five-year-boundary UTC/local-day assertion and the snapshot deadline `2026-11-20T23:59:59-03:00`. The strongest alternative was to pass date-only strings through unchanged; it was rejected because browser UTC interpretation can shift their displayed day.

## Remaining implementation and activation gates

The scheduler now invokes association handoff repair only for selected v2 sources. Repair requires a current qualified document grant, does not revive exhausted queue jobs, and skips a source whose route is paused. Schema 18 adds a durable keyset cursor that advances past invalid records and wraps around to revisit repaired evidence. The PostgreSQL-enabled download, contract and listing command reported `Ran 89 tests in 36.162s — OK`, including a blocked-prefix and wraparound regression. This is not deployed; explicit recovery blocker visibility and the remaining activation gates below are still pending.

| Release | Remaining work |
| --- | --- |
| R1 integration | Complete backfill of legacy associations where archived evidence proves ownership. Canonical permission preservation and concurrent merge/admission safety now have PostgreSQL regressions. Keep ambiguous legacy inventories unresolved. |
| R2 | Extend acquired readers beyond the generic finite-page structures and existing rendering fallback; finish authority/reader administration and live source-family canaries. Exact institution-linked banca endpoints now receive deterministic scoped authority and sampled reader readiness without a preconfigured banca. A known host alone remains insufficient. |
| R3 | Complete broader employment-clause and cross-page context interpretation, historical legal-event reconciliation, multi-role reopening scenarios and the remaining service/API acceptance fixtures. Cited vacancy tables, opening-page regimes and publication-context refresh now have local pipeline tests. |
| R4 | Complete integrated incremental-link and qualified handoff recovery assertions and the measured throughput/recall comparison. Whole-request deadlines and shared publisher admission/cooldowns are implemented and locally tested; CPU stage consumers, automatic turn recovery and historical frontiers also have local tests. |
| R5 | Browser/API visibility, official canaries, complete migration/rollback rehearsal and controlled activation. |

No nationwide completeness, processing ETA, end-to-end catalog correctness or full acceptance-test pass is asserted by this receipt. Existing services continue to use their current configuration until a separately verified cutover.

## Maintenance commands

Run these only against the intended database using the existing `DATABASE_URL`/`DENTRO_DATA_DIR` configuration:

```sh
python -m app.ingestion_migrate preview
python -m app.ingestion_migrate schema
python -m app.ingestion_migrate channels --batch-size 100
```

`preview` opens the existing database read-only and performs no constructor migration. `schema` explicitly installs additive storage and leaves ownership routes unchanged.

`channels` installs stable aliases in bounded registry-ID order; continue with its returned `--after` cursor until `complete` is true. It does not approve sources or activate readers.

`route` requires its exact current epoch and a reason; `apply` refuses to run until `shared-resources` is paused and active affected leases have drained:

```sh
python -m app.ingestion_migrate route shared-resources paused --expected-epoch 0 --reason 'Compatible resource workers drained for migration'
python -m app.ingestion_migrate apply --migration-id operator-chosen-run-id --batch-size 100
```

The epoch `0` is valid only when the route does not exist. Read the actual route state before an existing-owner change; a conflicting epoch is rejected. Repeat `apply` with the same migration ID to continue, until `complete` is true. This raw-version backfill does not retire the legacy backlog, approve sources or activate ingestion.

The strongest alternative was to retain per-origin/per-revision jobs and only pin their bytes. It was rejected because immutable pinning would fix wrong inputs while preserving unnecessary work proportional to discovery paths and superseded versions.

For retained libraries, the strongest alternative was immediate rejection of every historical document missing new namespace metadata. It was rejected because that would retract existing public evidence before migration established its grants. The compatibility reader is explicitly separate from acquisition; new typed records cannot use it to authorize a fetch.

## Legacy ownership safeguards

Legacy recovery, semantic indexing, layout validation, workspace backfill and publication reassessment now share the processing ownership gate. The legacy dispatcher skips extraction recovery and progressive facts when shared processing belongs to v2 or is paused. Queue retry and promotion cannot revive work under a paused or replaced owner. The PostgreSQL-enabled contracts, listing, queue and recovery command reported `Ran 101 tests in 36.664s — OK`. A wider scheduler run retained 17 existing baseline errors and introduced none. The strongest alternative was cancelling the backlog without fencing its producers; it was rejected because recovery and scheduled dispatch could immediately recreate that work.

The production backup completed at 7.8 GB with SHA-256 `1fde1990dae0316caeb88242b2f752daff6d0102ad0c19cc00c1d609947387d7`. It is being restored into a disposable, network-isolated PostgreSQL container, not production. A read-only production preview counted 106,121 linked resource records and 571,785 pending jobs across four legacy attachment kinds; that is not a count of every pending job. A real CPU Docling fixture on the bare metal reported `Ran 1 test in 29.415s — OK`. Its first attempt lacked the archive's required scratch-space reserve; the corrected disposable container passed with a 4 GB scratch allowance. No GPU devices or production database credentials were given to that extraction test. No production schema, route or image has been changed.

## Manifested legacy job retirement

Schema 21 adds `ingestion_retirement_plans` and `ingestion_retired_jobs`. The explicit `retire-jobs` maintenance action requires both processing and publication to be paused and affected live leases to drain. A plan freezes the eligible legacy job kinds, paused route epochs and reason. Each bounded transaction journals the complete original row before cancelling that exact job; the keyset cursor commits with those rows. Current v2 tasks and unrelated source-validation tasks remain untouched. A short PostgreSQL queue-write lock prevents a lease from appearing between the drain check and cancellation. A changed epoch or reason requires a new migration ID. No generic replay command is provided: cancelled legacy work must not restart without proved current ownership.

The PostgreSQL-enabled migration command reported `Ran 18 tests in 3.953s — OK`, including batch restart, exact original payload/state, expired versus active leases, current v2 publication jobs and an interrupted transaction that rolls back the entire batch. The preceding migration/contracts run reported `Ran 65 tests in 18.219s — OK`. The strongest alternative was deleting all legacy queue rows; it was rejected because it loses provenance and can retire unrelated or still-running work. This implementation is local and has not cancelled any production jobs.

```sh
python -m app.ingestion_migrate retire-jobs --migration-id operator-chosen-run-id --reason 'Manifested superseded legacy processing' --batch-size 100
```

Repeat with exactly the same migration ID and reason until `complete` is true. The returned ID has a `jobs:` namespace, distinct from raw-resource metadata migration. This is one migration safety component, not a complete cutover or catalog rollback.

## Flattened PDF role fields

The deterministic role parser separates job titles and specialties from inline requirements and other labeled columns. Thus `Analista administrativo | Requisitos: informática básica` cannot confirm an IT-specific vacancy when PDF extraction puts multiple columns on one line. The PostgreSQL-enabled role/facts/projection command reported `Ran 26 tests in 13.164s — OK`. The strongest alternative was matching IT vocabulary anywhere in the extracted role line; it was rejected because required computer literacy does not make an administrative job an IT role. General table extraction remains incomplete.

## Cohort catalog rollback and retained-fact resume

Schema 22 adds explicit catalog checkpoints and per-workspace baseline items. The maintenance CLI captures up to 64 named canonical workspaces after their source, shared-processing and publication routes are paused. Restoration affects only those catalog rows, appends compatible opportunity history and advances publication revisions; newly introduced records become non-public without deleting their identity or evidence. Existing unrelated catalog rows, saved references, user profiles and private uploads remain in place. A restored checkpoint can be published through the existing snapshot worker while ingestion stays paused. After explicit v2 ownership changes, resume dirties workspace projections even when extraction generations already match; it does not reset extraction generations or page caches.

Stored fact projection now pins the current read-owner epoch and revalidates official grants, rather than requiring the completed worker's historic epoch to remain active. Its commit still rejects a changed read owner. The PostgreSQL-enabled cutover, projection, migration and stored-text command reported `Ran 46 tests in 27.560s — OK`. The actual fixture publishes the restored catalog, changes ownership epochs, rebuilds an active opportunity from retained cited facts and proves no additional CPU turn or page extraction occurred. Tests also preserve profile changes made after checkpoint capture, saved IDs and private document paths. An initial fixture attempted to insert an already-created projection request; it was corrected to update the actual retained request.

The strongest alternative was restoring the entire old database. It was rejected because that would overwrite later user settings/uploads and valid evidence from unaffected cohorts. These commands are backend maintenance interfaces only; there is no browser rollback control. They do not yet supply automatic mappings for ambiguous legacy identities, broad cutover acceptance or all pending-worker rebind cases.

```sh
python -m app.ingestion_migrate catalog-checkpoint --checkpoint-id operator-chosen-cohort --workspace-id proved-canonical-id
python -m app.ingestion_migrate catalog-restore --checkpoint-id operator-chosen-cohort
python -m app.ingestion_migrate catalog-resume --checkpoint-id operator-chosen-cohort
```

The first two require the cohort's source, shared-processing and publication routes to be paused. Restore reports `publication: pending`; publication must run under a new explicit publication owner. Resume requires all those routes to be v2 and requests projection work; it does not itself declare publication complete.

## Restore rehearsal integrity finding

The 7.8 GB compressed backup retained its recorded SHA-256, but `pg_restore` failed with `could not uncompress data: incorrect data check`. It is not a verified backup or successful restore. Production remains untouched. A replacement uncompressed custom-format dump is being captured with strict exit-status checks and separate error logging; it will not be treated as usable until restoration succeeds. The public archive manifest records 317,074 aliases, 56,395,052,634 alias bytes and 16 independently verified sample digests. Its SHA-256 is `aaba4f935a9f23c9e84f1c29e28b39d5a74eb3b27c1ff039ecc672f906f81ca0`. Alias bytes include hard-linked duplicates and are not physical disk usage. This is a manifest plus sample verification, not a separate full copy of archive bytes or protection against loss of the NVMe.

## Unfinished association recovery after an owner change

Selected-source recovery now captures the current v2 owner and revalidates the exact official resource permission before retargeting an unfinished association. It preserves semantic generations, the input fingerprint and association failure allowance. Paused/revoked sources remain blocked, dead work is not revived, and an old executing worker still cannot commit. The PostgreSQL-enabled downloads/contracts/cutover command reported `Ran 79 tests in 34.836s — OK`, including a real native PDF extraction after the old task was fenced and cancelled. The first run used the wrong expected acknowledgement name (`applied`); the actual public result is `succeeded`, and the corrected stable run passed. The strongest alternative was treating an epoch change as new document content; it was rejected because that would reset allowances and reprocess unchanged evidence.

## Candidate image and complete local regression

At backend commit `96abe558f9d6546e7e427c906141cd98d775ea3c`, the PostgreSQL-enabled ingestion suite reported `Ran 481 tests in 230.896s — OK (skipped=1)`. The actual CPU Docling smoke remains separately recorded above. The broader backend run reported `Ran 1441 tests in 438.824s — FAILED (failures=3, errors=57, skipped=396)`; all 60 failing test identifiers match the pre-existing baseline, with no newly failing identifiers. These runs precede the HTTP-deadline addition below.

A candidate image was built on the bare metal from the existing runtime dependencies, without installing packages: `dentro-runtime:ingestion-v2-96abe55`, image ID `sha256:375c481f588767f3dce020e21832dc33b79c17f688ddef1d205c739ab55b1126`, 1,039,662,375 bytes. All 323 tracked backend file hashes matched the uploaded commit. Embedded CLI schema/preview commands passed on empty SQLite and isolated PostgreSQL databases. PostgreSQL schema application repeated at version 22 without activation; explicit pause/apply/retire commands completed on that empty fixture. This is a built and smoke-tested candidate, not a deployment, populated migration rehearsal or source activation.

The replacement uncompressed dump completed at 73,801,212,281 bytes with an empty dump error log and passed full archive decoding to `/dev/null`. Its restore is running in the network-isolated disposable database. The long SSH connection reset before returning the checksum, so verification/restoration now uses a detached server job with persistent state and error logs. Only the clone's restore sessions use its already-supported LZ4 TOAST compression; production PostgreSQL settings remain unchanged. Restore success and populated migration remain unverified.

## Total public-request deadlines

V2 listing enumeration, candidate-page inspection and owned-file downloads now execute HTTP work in short-lived processes with total request deadlines. The boundary includes DNS, redirects, body reading and browser-fallback waiting. A timed-out process group receives termination and then forced termination when needed; the leader is reaped before scratch files are removed. Database/model credentials are excluded from the child's environment and GPU visibility is masked. Anonymous form cookies, POST bytes, HTTP status/retry headers and browser/HTTP provenance survive the boundary. The listing policy uses a context-local switch, so unrelated collector threads retain their existing transport behavior.

The PostgreSQL-enabled deadline/downloads/inspection/listing command reported `Ran 69 tests in 28.557s — OK`; the collector regression reported `Ran 319 tests in 2.944s — OK`. Tests use real short-lived processes at the transport boundary, including a process that ignores termination, and a real child that rejects a private-address URL. These are not live official-source canary receipts. The strongest alternative was relying solely on urllib's socket timeout; it was rejected because DNS and a response that repeatedly delivers small amounts of data can outlive a per-socket timeout. Shared host rate limiting, integrated throughput/recall and the remaining R4 gates are still incomplete.

## Publisher-role identity and concurrent discovery

Registry discovery and URL lookup now include publisher role as well as jurisdiction, power and geography. An institution and a gazette can therefore share an official URL without one silently absorbing the other. New discoveries serialize on that exact identity before checking/inserting, preventing simultaneous parent paths from creating different registry IDs. Existing records and aliases are retained. The PostgreSQL-enabled registry/discovery/authority command reported `Ran 62 tests in 16.265s — OK`, including eight concurrent independent discovery connections. An existing reuse fixture incorrectly modeled its institution as a gazette; it now declares the role that its directory actually discovers.

The strongest alternative was a new unique database constraint over all existing publisher rows. It was rejected because older duplicates require evidenced consolidation first; an insertion lock prevents new duplicates without deleting or forcibly merging reviewed sources. After the request-deadline change, the full PostgreSQL-enabled ingestion suite reported `Ran 488 tests in 189.808s — OK (skipped=1)`; this preceded the publisher-role fix, whose targeted result is above.

## Official directory admission consumer

Schema 23 stores `ingestion_directory_decisions`. An explicitly configured, verified directory now feeds institution discovery through the normal listing → queued admission path. The consumer reparses archived literal evidence, requires an explicit institution name/native ID and jurisdiction/power, and checks geographic IDs against the database-owned IBGE inventory. It reuses an existing exact source or registers a new one, approves only the proved institution relationship and leaves a technical reader-validation task. A verified institution with an unconfigured reader is not yet a collecting source. Root trust and explicit administrator rejections are preserved; a directory does not establish a gazette or organizer relationship merely by linking to it.

Each row retains its approved/pending/rejected disposition and precise reason in the new table. Missing identity, invalid geography, impossible municipal judiciary and changed namespaces do not become fabricated sources or concursos. Pending technical mappings remain engineering work. These detailed row dispositions are backend/database functionality and do not yet have their own browser interface. Directory dispatch uses only a current inventory lane rather than repeating an unnecessary historical sweep; coverage receipts identify institution-directory inventory separately from publication lists.

The PostgreSQL-enabled directory/authority/listing command reported `Ran 68 tests in 20.369s — OK`. Its integrated case runs the actual JSON listing parser and dispatcher with only HTTP mocked, discovers an unknown institution, proves a single current lane, and enqueues no PDF download. The directory/authority/registry/discovery/reader command reported `Ran 87 tests in 25.624s — OK`. Tests include idempotent replay, explicit rejections, unknown IBGE IDs and revoked directory authority. A PostgreSQL barrier test runs simultaneous child approvals against a shared authority chain; the committing transaction locks the complete chain/candidate set before rechecking authority, avoiding shared-lock upgrades. An earlier integration assertion used `listing_complete`, but the existing acknowledgement is `idle`; the corrected stable run is recorded above.

The strongest alternative was approving links from their names, domains or model confidence. It was rejected because none proves the explicit official institution/scope relationship. This consumer still requires configured verified directory readers; it does not independently invent those readers, approve trust roots, map every municipality or solve organizer ownership.

## Populated schema rehearsal

The replacement restore completed with no restore-log errors. The frozen `96abe55` candidate then applied schema 22 twice against that populated, network-isolated copy. The counts remained exactly 106,152 linked resources, 221,358 resource origins, 568 workspaces, 2,281,305 original observations, one user, zero private uploads and zero saved records. There were 591,796 pending jobs across the four attachment kinds and no active copied leases. These are snapshot counts, not the later live database counts. The next isolated rehearsal is running channel backfill, immutable metadata import and manifested legacy retirement; no production schema, route or job has been changed.

## Populated legacy alias conflict and bounded quarantine

The populated channel backfill found two older registry records for the same Justiça Militar gazette URL and scope, both claiming `source_67c726cf053f260b4855bf80`. The previous implementation raised `Source alias has conflicting registry channel ownership` and rolled back that batch. No catalog/private data was changed, and the failed rehearsal logs remain saved.

Schema 24 now retains every channel claim in `ingestion_channel_alias_claims`. A contested alias keeps its original mapping for audit but cannot act as a v2 reader. Matching current recipes stay technically unconfigured with `ambiguous_registry_alias`; a successful HTTP probe cannot clear the ambiguity. The backfill reports the count and continues other registry entries. New unambiguous recipes can progress without deleting historical aliases. Account-alias binding reports a route/dependency failure rather than crashing the dispatch loop. Resolving competing publisher ownership is engineering identity consolidation, based on evidence; no entry is silently chosen by name or URL.

The PostgreSQL-enabled registry/reader/directory/listing command reported `Ran 64 tests in 19.585s — OK`. Independent barrier-controlled PostgreSQL connections cover both one shared alias and crossed aliases in separate batches. The complete batch alias set is locked before reader rows, and source rows are locked before snapshotting their recipes. Original mappings/channels remain, and a probe cannot bypass quarantine. The strongest alternative was assigning the alias to whichever duplicate was processed last; it was rejected because that can transfer evidence to a different publisher without proof. This fix has not run against production.

## Fault isolation in typed institution directories

JSON authority-directory readers now retain an unreadable institution row without abandoning valid later rows. The retained record cites the listing as evidence, has no authority claim or outgoing publisher links, and records `directory_row_unreadable`. Admission stores `directory_record_unreadable` in `ingestion_directory_decisions`; this is backend engineering diagnostic information, not a verified institution or a concurso. A repaired native record keeps its identity and advances its semantic revision. Broken reader paths, invalid root/tree schemas, conflicting native IDs and ordinary publication readers remain strict failures. This isolation currently applies only to explicitly configured typed JSON directories.

The actual parser/queued-admission/PostgreSQL command reported `Ran 56 tests in 14.736s — OK`. The collector regression reported `Ran 323 tests in 2.730s — OK`. The integrated test proves a missing website cannot promote the directory URL to an institution, no PDF download is enqueued, and a corrected row recovers while retaining its old decision. The strongest alternative was skipping malformed rows; it was rejected because that hides missing institution coverage and prevents a stable native row from recovering transparently.

Before this change, the complete PostgreSQL ingestion command reported `Ran 520 tests in 219.110s — OK (skipped=1)`. The broader backend command reported `Ran 1481 tests in 384.104s — FAILED (failures=3, errors=57, skipped=414)`; its 60 failing identifiers exactly match the recorded baseline, with no new failing identifiers. The separate actual CPU Docling smoke remains the evidence for the skipped dependency-specific test. These results do not satisfy the remaining live canary, browser, throughput or production activation gates.

## Future publication dates and safe time-based resume

Workspace currentness now applies both ends of the rolling discovery window using the Brazilian calendar day. A publication dated after the evaluation day is excluded with `original_publication_after_clock`, matching the existing public age filter. When it enters the window, projection can resume its already-queued remaining pages without resetting extraction generations, retry allowances or page caches. The existing closed/finalized/suspended guard still requires an explicit reopening; advancing the clock alone cannot restart those concursos.

The PostgreSQL-enabled lifecycle/projection/cutover command reported `Ran 39 tests in 15.149s — OK`. The integrated case uses an actual two-page PDF, extracts only its preview, suppresses its pending second page, then readmits that page after the original publication day arrives. No extra extraction turn occurs during re-projection. The strongest alternative was relying only on the public catalog age filter; it was rejected because it leaves the processing state inconsistent and can waste deep extraction before the publication enters the window. This remains tested local code, not a production deployment.

## Versioned fact vocabulary and bounded refresh

Schema 25 retains parser/extraction revisions, IT vocabulary and IBGE state names in `ingestion_fact_policies`; revision 1 remains reserved for old facts whose exact reference input was not pinned. Page facts use the resulting revision, and catalog projection records which revision it used in `ingestion_projection_fact_inputs`. A reference change makes old classification ineligible for current projection. The selected-source scheduler rotates through at most 100 associations per dispatch, parses only existing accepted pages in eight-page jobs, and preserves original page caches, association generations and failure allowances. Blocked records cannot hold the scan cursor indefinitely. Reverting to a retained vocabulary can reuse its already-derived facts without parsing or extraction. Source/import timestamps and term order do not create another revision.

The PostgreSQL-enabled fact-refresh/facts/projection/unit/cutover command reported `Ran 53 tests in 33.378s — OK`. Its actual nine-page fixture retains both fact revisions, performs no additional extraction turns and leaves the extraction association unchanged. Other assertions cover a changed territory name, simultaneous policy registration on eight independent connections, current catalog retraction/recovery, blocked-prefix continuation and a dead fact job that remains dead until its effective policy changes. Policy allocation commits separately before domain locks; committing workers recheck their reference fingerprint, permission, lease and input. This feature is backend/scheduler functionality; no reference-policy browser editor was added.

The strongest alternative was deleting classifications and re-extracting every PDF whenever reference data changed. It was rejected because it discards useful history and repeats expensive work despite having validated text. This does not yet cover changed publication metadata outside an association's effective input, historical overwritten legal events or generalized job tables. No new package, model or GPU service was used.

## Pipelined bounded queue retirement

Legacy retirement now pipelines manifest inserts and cancellations through the existing PostgreSQL adapter instead of waiting for two individual database round trips per queue row. The same route/table locks, 1,000-row maximum, input validation, exact original rows and atomic cursor transaction remain. The PostgreSQL-enabled migration command reported `Ran 20 tests in 5.848s — OK`, including a real database trigger that rejects cancellation after manifest insertion; the manifest, migration cursor and every cancellation roll back together.

A local PostgreSQL comparison used six fresh schemas with 1,000 jobs each while other regression work was active: median baseline 0.2478 seconds, pipelined 0.0692 seconds. The [benchmark receipt](ingestion-retirement-benchmark.json) records every run. This measures that fixture, not production throughput or the full crawler. The strongest alternative was generating audit JSON entirely through database-specific SQL; it was rejected because it bypasses the shared bounded encoder and adds a second SQLite/PostgreSQL audit representation. This change has not retired production work.

## Fact refresh across an ownership change

A new fact worker now uses its own current source/shared fence when reading an older extraction input. It still verifies the current official grant, canonical association, unchanged desired input and lease; the original extraction fence remains provenance. Continuations keep the new worker fence. A stale worker cannot commit, a paused source cannot schedule refresh, and the old association does not need a new extraction generation merely to reclassify accepted text.

The PostgreSQL-enabled refresh/facts/projection/cutover command reported `Ran 45 tests in 33.499s — OK`. The new nine-page case fences an executing old worker, explicitly resumes the source under a new epoch, processes two fact turns and proves extraction generations, association retry allowances and physical extraction-turn count remain unchanged. The strongest alternative was rebinding every extraction association before reading its cached text; it was rejected because the current grant plus the new worker fence already establish safe read/write ownership without mutating completed extraction provenance.

Before the retirement and final owner-refresh additions, the complete PostgreSQL ingestion run reported `Ran 540 tests in 240.272s — OK (skipped=1)`. The broader backend run reported `Ran 1501 tests in 408.644s — FAILED (failures=3, errors=57, skipped=424)`; all 60 failing identifiers match the baseline, with none introduced or resolved. The retirement and owner-refresh focused runs above cover their subsequent changes. Production still runs the previous application; the new image is being used only against the restored isolated copy.

## Completed populated metadata/queue rehearsal

The `be93a27` candidate image (`sha256:e197314ab25eefcf3f8e0ebbc31dfe388ff2a35be38fc78dffb87b3e41a65d23`, 1,039,737,961 bytes) completed the isolated populated rehearsal under `20261105T001828Z/populated-bulk`. All 331 tracked backend files matched the uploaded commit. The earlier alias-fix rehearsal was stopped at a transactional checkpoint and resumed with the pipelined writer; its logs and committed journal remain saved. This is an isolated candidate, not the production application image.

The rehearsal preserved signatures/counts for the user, preferences, selected sources, 28 opportunities, one opportunity alias, 28 catalog records and 568 workspaces. It verified 16 imported archive digests and found zero retired-job payload/state mismatches. Both manifest and migration replay were idempotent. A separate read-only bounded scan checked all 28,582 imported version locators: zero missing files, unsafe paths or digest/filename mismatches. That scan proves availability, not a hash check of every archive byte. The full PostgreSQL ingestion run before the final fact-owner and compact-import changes reported `Ran 542 tests in 227.867s — OK (skipped=1)`; their focused tests are recorded separately.

The original metadata pass retained 28,582 versions, recorded 77,343 resources awaiting download and rejected 227 metadata bodies. A size-only diagnostic established that all 227 exceed the 1 MiB new-version payload limit: 1,048,940–29,675,452 bytes, 824,048,658 bytes in total. A diagnostic that attempted to buffer them together exited 137 under its isolated 512 MiB limit; no production service or data was modified by it.

## Compact legacy version import and repair

Legacy import now keeps the file URL/digest/archive/media/HTTP receipt in the immutable version and leaves extracted pages in the original legacy record and evidence ledger. Each migration receipt retains the original metadata SHA-256. Imports read one row at a time with an explicit 32 MiB read limit; larger rows record `metadata_read_limit_exceeded`, rather than being loaded or mislabeled as an absent download. This status is stored in `ingestion_migration_items` and requires engineering recovery of that metadata. It has no dedicated browser interface.

`repair-metadata` revisits rejected rows from a named migration through a separate resumable journal. It requires paused shared processing, creates no document ownership or acquisition work, and preserves the earlier failure receipt. The migration/cutover command reported `Ran 32 tests in 9.631s — OK`, including real PostgreSQL, large extracted text, the read limit, original receipt preservation, continuation and idempotence. The strongest alternative was raising the global version-payload limit; it was rejected because it duplicates extracted text and still allows batches to buffer hundreds of megabytes.

```sh
python -m app.ingestion_migrate repair-metadata --migration-id original-migration-run-id --batch-size 25
```

Repeat the same command until complete. Any remaining failed records retain their original bodies; after engineering changes their input, the returned repair migration ID can be used as the source for a new explicit repair pass. This command is not an automatic production retry or full association consolidation.

## Compact repair and final verification receipt

The `8683723` candidate (`sha256:9d1cda9533d5dced07d1b02e5195f992f3b8fe5598093cbabcf216250b1ebc8f`, 1,039,747,137 bytes) recovered all 227 rejected metadata records on the restored copy. Original failure receipts remain; repaired versions have unresolved ownership until independently proved. The catalog/account signatures still match the original rehearsal. Sixteen repaired archive digests passed, and the final bounded reference-manifest scan covered all 28,809 versions with zero missing paths, unsafe locators or filename mismatches. It independently hashed 32 sample files with zero mismatches; manifest SHA-256 is `78ac4653f8bb26517b9535d691c877f873cb9c94bb3fe392c680a52771ff9238`. This is a compatible reference manifest with sampled byte verification, not a second physical copy of every archive file.

All 331 tracked backend files matched the uploaded commit. The embedded maintenance CLI reported schema 25 with `activation: unchanged`; repeating `repair-metadata` returned the same 227 recovered versions and `complete: true`. The final local PostgreSQL ingestion run reported `Ran 550 tests in 219.753s — OK (skipped=1)`. The dependency-specific Docling execution was verified separately earlier; this run added no package or GPU activity. No production schema, application image, source route or queue was changed by the rehearsal.

## Verified gazette issuers reach catalog publication

Schema 26 adds a derived institution-name index and workspace-to-authority dependencies. An explicit issuer in a verified gazette act can now resolve to one currently verified institution in the same jurisdiction and territory. The workspace keeps that institution's branch and geography, rather than adopting the gazette's branch. Competing institutions, conflicting verified scopes, absent issuers and unmatched locations remain provisional. Only typography and a trailing acronym are normalized; source labels, shared hosts and similar titles do not establish identity.

Admission retains the issuer's authority chain and the original opening-date citation. A dated operative opening in an isolated act can establish its original publication date; an amendment or recent edition date cannot refresh an older concurso. Existing identity rules coalesce an institution listing and gazette publication of the same evidenced edition. Native text already indexed from the act reaches role/schedule facts and the active catalog without downloading the institution site or re-extracting that PDF. An authorization can publish with IT roles explicitly unconfirmed.

The scheduler revisits a bounded, cursor-based batch of stored identities for selected v2 sources when verified institution evidence arrives later. It queues admission rather than recrawling, preserves workspace identity and leaves inspection budgets unchanged. Revoking the institution or an official directory ancestor requests catalog re-evaluation; projection checks current employer authority again before committing. This extends SRC-04, ID-01/02 and CAT-01/02 backend coverage; it does not establish their complete browser or live-source acceptance.

Registry revisions maintain the derived index. For an existing database, rerun the existing bounded `python -m app.ingestion_migrate channels --batch-size 100` backfill, continuing with its returned `after` cursor until complete, before evaluating this path. The command does not activate routes. No separate source of authority or new dependency was introduced.

The focused PostgreSQL-enabled employer/admission/projection/authority/directory run reported `Ran 124 tests in 57.365s — OK`; the existing source-registry regression reported `Ran 9 tests in 6.143s — OK`. The final full PostgreSQL-enabled ingestion run, including issuer-cursor, old-opening and directory-ancestor cases, reported `Ran 576 tests in 270.365s — OK (skipped=1)`. The dependency-specific Docling test remains skipped in this image and was separately verified earlier; this change adds no dependency or GPU activity. The strongest alternative was fuzzy issuer matching across the source inventory; it was rejected because a plausible name is insufficient to merge employers or editions. These changes are local implementation, not a deployment or activation. Organizer-only inspection, generalized table extraction and the remaining live/browser rollout gates are still incomplete.

## Cited vacancy tables enter the fact pipeline

The role parser now consumes accepted Markdown vacancy tables and retained Docling cell coordinates. Job/specialty columns establish IT relevance using the existing database vocabulary; requirements never supply it. Regime and workplace values stay within their own row. Empty cells do not inherit neighbouring values; explicit non-overlapping Docling spans can share a value. A vacancy-count column and literal count/reserve entry are required. Syllabus tables, cross-page ownership, invalid dimensions and ambiguous headers cannot establish vacancies. Repeated extraction or a GPU is not needed to interpret accepted table text.

An overlapping cell invalidates its affected rows, not the entire table. Diagnostics are retained as `table_issues` in `ingestion_page_facts.payload`; they describe extraction ambiguity for engineering and have no dedicated browser interface. They do not claim that extraction or nationwide coverage is complete. Citations retain physical page, text hash, table/row/column locators and the original row/header values. The layout contract follows the existing [Docling table-cell schema](https://github.com/docling-project/docling-core/blob/main/docling_core/types/doc/items/table/table_data.py); no package or model was added. Parser revision 3 makes the existing bounded fact-refresh worker revisit retained text without resetting extraction generations or budgets.

The event parser also excludes vacancy-table headings from role restrictions on a general registration clause, while retaining an actual named-role restriction. The initial integration test exposed this defect; another failure was traced to the synthetic PDF font corrupting the accented `Lotação` header. The fixture now uses ASCII for that generated PDF, rather than teaching production parsing to accept corrupted headers.

The PostgreSQL-enabled role-table/role/event/fact/refresh/projection command reported `Ran 70 tests in 31.321s — OK`. An isolated existing Docling image, offline with two CPUs, four GiB RAM and no GPU, reported `Ran 1 test in 15.930s — OK`: the actual edital fixture produced a cited `Analista de Sistemas I` row using the production reference vocabulary. Additional CPU inspection of pages 3–4 recovered their readable job rows and kept a conflicting footer row unresolved. This is a fixture result, not a bare-metal throughput measurement or an assertion of complete extraction for that edital.

The strongest alternative was matching IT terms anywhere in flattened table text. It was rejected because an administrative job's computer-literacy requirement can then become a false IT vacancy. Global employment clauses, municipality-to-state inference and more complex cross-page table continuations are not implemented by this change. It has not been deployed or activated.

## Edition-specific organizer ingestion and recovery

Schema 27 retains exact organizer-page relationships in `ingestion_organizer_links`, indexed by URL and edital identity. An admitted institution's verified, scoped content must explicitly identify the banca link inside the matching edition. The retained evidence includes the institution's authority, inspected-page digest, literal link and ordinal. Neither a bank name nor a common hostname grants its other pages or concursos access to that workspace. This metadata currently has no dedicated browser editor.

An existing approved organizer reader can now resolve the matching institution/edition, join its canonical workspace, inspect its configured content area and inventory its own files. A different URL, edital, employer or ambiguous institution scope remains unresolved without document acquisition. Social and unrelated links cannot establish the relationship. File permissions remain exact for external storage. Revoking the institution or its inspected relationship fences acquisition, CPU inspection checkpoints, catalog confirmation and chatbot text access, even while the organizer itself remains approved.

When the exact institutional link appears after an organizer record was blocked, a selected-source-only, bounded scheduler scan queues admission once for that new evidence. It preserves spent inspection budgets and does not loop unchanged failures. A paused source cannot use it. The existing issuer refresh handles provisional workspaces; this additional repair covers blocked records that never acquired a workspace. It does not auto-approve a newly discovered organizer website or supply a missing reader recipe. Those source-acquisition steps remain part of R2.

The PostgreSQL concurrency test demonstrated that the pre-change admission order holds the global admission lock while waiting for a parent publication. Running that test with the previous committed admission module reported `Ran 1 test in 1.353s — FAILED (failures=1)`, specifically `A blocked organizer must leave the admission pool available to its parent`. Admission now locks the required parent evidence before the global admission lock; file reads follow the same organizer-then-parent record order. Replaying an institutional link after organizer admission also rebuilds its institutional root, preventing a circular evidence chain.

Before the final lock-order/chat-access assertions, the full PostgreSQL-enabled ingestion suite reported `Ran 622 tests in 282.063s — OK (skipped=2)`. The separate actual CPU table execution is recorded above; the other skipped Docling consumer was verified earlier. The subsequent employer/admission/download/container/inspection/organizer run reported `Ran 153 tests in 97.466s — OK`. Final organizer/workspace-text/inspection verification reported `Ran 59 tests in 49.546s — OK`, including the concurrency regression, no-fetch cases, later-proof recovery, catalog publication/revocation and revoked chat-context protection.

The existing regional-settings screen now explains the unconfirmed organizer relationship and its automatic evidence-triggered retry. Frontend tests reported `# tests 55`, `# pass 55`, `# fail 0`; `npm run build` reported `✓ built in 268ms`. These are component/build checks, not a live browser acceptance receipt. The strongest alternative was treating an approved organizer host as authority for all its listings; it was rejected because that would attach unrelated institutions and editions. No package, model or GPU configuration changed. A read-only host inventory still showed the previous production images and a running BH Maps worker; no host service was changed, and this implementation is not deployed or activated.

## Finite single-page HTML reader

The generic structural HTML reader now supports `record_reader.self_link: true`: one declared content area and one explicit title selector represent the current page, without requiring an anchor linking back to itself. Multiple bodies/titles, missing headings, invalid selectors and contradictory continuation links fail validation. The page supplies neither an invented institution nor a fetched-at publication date. A changed edital heading on a reused URL creates a distinct record identity.

This mode only declares that exact page's finite extent. Coverage records label it `concurso_page` and keep `national_coverage_verified: false`; it is not evidence that a banca's complete listing or archive was searched. Related links remain observations until admission and ownership checks authorize them. A typed collection with a nonzero legacy document limit still performs no linked PDF acquisition.

Inspection reuses the digest-verified listing archive in a supervised CPU turn. It spends zero additional page fetches, retains the ordinary active-time budget and rechecks current institutional organizer authority before committing. Generic listings remain barred from this exception. The PostgreSQL-enabled single-page organizer-chain/inspection/registry run reported `Ran 32 tests in 14.352s — OK`: one listing request led to the same canonical edition and one owned file, without another inspection HTTP request. The collector regression reported `Ran 330 tests in 2.887s — OK`; final focused reader/typed-listing validation, including malformed-selector rejection, reported `Ran 27 tests in 0.055s — OK`.

The strongest alternative was a publisher-specific adapter or a synthetic self-link inserted into downloaded HTML. It was rejected because a current-page record is a reusable structural reader capability and archived bytes must remain unchanged. This is a reader building block; automatic registration/approval of a newly observed organizer endpoint and safe source-owner routing still require integration. No source route or deployed service was changed.

## Verified ownership for new account query aliases

The existing queue already rejects legacy ingestion while shared processing belongs to v2. The scheduler nevertheless treated a newly selected account-specific source ID as legacy, so no listing job or visible activation reason was produced. Running the new PostgreSQL scheduler regression with the previous dispatcher reported `Ran 1 test in 1.666s — FAILED (failures=1)`: `A selected query must inherit its verified activated publisher channel`.

The scheduler now lets an unowned query alias inherit v2 only from an explicitly activated, unambiguous alias of the same current registry channel and reader recipe. It rechecks authority, locks the route set before registry/reader rows, preserves explicit paused/legacy/shadow owners, and records the parent owner fence and reader revision in the new route receipt. An unactivated different publisher remains blocked, even on the same host. Schema 28 adds the channel/source lookup index. It introduces no source-specific rules or new dependencies.

Missing-owner blocks and incompatible explicit legacy owners are now visible through the account-scoped research-status API while shared v2 control is active. Activating the existing verified publisher channel lets the next scheduler pass recover its unowned query automatically. Legacy deployments do not show stale v2 limitations after rollback. Registry-maintenance jobs (`coverage`, `source_validation`, `source_assessment`, `source_repair`) can retain their source's v2 fence; this exception does not apply to legacy collection, history or document production.

The PostgreSQL-enabled source-owner/listing/research/queue run reported `Ran 68 tests in 29.757s — OK`. The final focused ownership run reported `Ran 21 tests in 9.715s — OK`; the ownership/durable-worker/research regression reported `Ran 51 tests in 26.379s — OK`, including concurrent alias creation with one epoch, cross-account visibility, explicit stops, revocation, stale recipes and a separate verified institution sharing a host. The strongest alternative was automatically activating every new source or requiring manual activation of every user's query ID; neither preserves both publisher-level evidence and dynamic account configuration. New publisher families still need their source/reader gates; host matching cannot activate them.

This remains local implementation. The read-only bare-metal health request returned `{"status":"ok","storage":"postgresql"}` from the existing application. No production route, queue, application image or shared GPU service was changed.

## Opening-page employment frameworks

Accepted opening-page text can now supply an explicitly general statutory/CLT clause to later roles in that same owned document. Its citation retains the original passage, physical page, digest, unit and general-vacancy scope. An isolated act uses its own first physical page and cannot borrow a neighbouring act's framework. A different PDF, non-opening page, named-role restriction, negative/conditional statement or syllabus section cannot establish a general regime. Bare statute-number interpretation and global clauses outside that owned opening page remain unsupported; no regime is inferred from the institution's name or legal nature.

Reconciliation keeps row-specific and general evidence separate. A general clause cannot hide conflicting role proposals. Literal conflicts retain `regime_conflict: true` and their original citation in page/workspace facts, with the regime remaining unknown. This metadata has no dedicated browser badge; the existing preliminary eligibility view still reports the unknown regime. Parser revision 4 lets the existing bounded fact-refresh worker recover these facts from retained text without downloading or re-extracting the file.

The PostgreSQL-enabled employment/role/fact/refresh/projection command reported `Ran 58 tests in 38.147s — OK`; final employment/role assertions after clause-boundary refinement reported `Ran 20 tests in 2.686s — OK`. The two-page pipeline test combines an opening-page regime, later IT role/workplace and registration dates into an active decision while extraction generations and physical turn counts remain unchanged. An actual Docling CPU test, offline with two CPUs and four GiB RAM, reported `Ran 1 test in 21.886s — OK`: both actual edital pages passed native-number preservation and the opening CLT clause supplied the later cited `Analista de Sistemas I` regime. Its table row alone still had an unknown regime; the original row evidence was not modified.

The strongest alternative was using the órgão's legal nature or copying an adjacent role's regime. It was rejected because neither is the edital's governing employment evidence. The change adds no model, package or GPU work and is not deployed or activated.

## Expired registration and official legal updates

A cited deadline covering every registration now excludes an expired concurso before complete role extraction. A newer, effective role/block registration change prevents premature global exclusion; older or not-yet-effective changes do not. The pre-fix lifecycle command reported `Ran 18 tests in 0.003s — FAILED (failures=2)`; the corrected lifecycle command reported `Ran 18 tests in 0.001s — OK`.

Closed concursos retain their official container scans and positively owned files explicitly labelled as schedule or lifecycle updates. Other original/supplementary downloads and deep extraction stop. An exclusion for the rolling window or unsupported eligibility cannot borrow an old closed status to acquire more files. Download permission is checked against the current workspace; another current concurso can still sponsor a shared file. Read permission for already retained official text remains separate, preserving details/chat while profile analysis is disabled.

Projection now removes suppressed idle subjects from CPU readiness under the existing admission-pool lock, acquired before workspace/association locks. A worker holding an already-claimed job acknowledges suppression without launching a child or spending a processing attempt. A suppression/input change during admission demotes that unchanged readiness before deferring. Physical children already running retain their slots until confirmed exit. Explicit reopening can resume retained work without resetting generations, caches or retry allowances. Parser policy revision 5 triggers bounded fact/projection refresh from retained text.

The PostgreSQL-enabled lifecycle/projection/download/container command reported `Ran 86 tests in 57.939s — OK`, covering global closure before full role processing, a claimed deep job, shared acquisition, retained legal-update extraction, explicit reopening and unchanged processing budgets. The final projection/download run, including readiness demotion and the outside-window acquisition guard, reported `Ran 54 tests in 57.496s — OK`.

The strongest alternative was stopping every file for a closed concurso. It was rejected because that would also hide a later official reopening or homologation. This policy uses finite CPU processing for clearly identified legal updates; opaque or misleading file labels still need the unresolved-relationship/reader workflow. It adds no dependencies, GPU work or production activation.

The complete PostgreSQL-enabled ingestion discovery command reported `Ran 680 tests in 418.101s — OK (skipped=3)`. Its three dependency-specific skips are the dedicated CPU layout consumer and two actual edital-table tests; their separate image run is recorded below. This regression result does not replace the outstanding live-source, browser, throughput or production-cutover gates.

The dedicated image then reported `Ran 3 tests in 54.774s — OK`, offline with two CPUs, four GiB RAM, the existing read-only model volume and no GPU devices. This executes the real bounded layout consumer and both edital/table assertions. Tesseract emitted an orientation-detection warning (`Too few characters. Skipping this page`) for a sparse OCR region; the tested accepted-page, numerical-preservation, IT-row and employment-citation assertions all passed. This is not evidence that every possible PDF extracts correctly. `git diff --check` also completed with no output.

## Refresh publication context without extracting the PDF again

The pre-fix regression reported `Ran 1 test in 1.244s — FAILED (failures=1)`: correcting an owned document's publication metadata scheduled zero fact refreshes. Fact cache identity previously covered association generation, page/stage and parser policy, but not the publication metadata supplied to event interpretation.

Facts now retain a fingerprint of their exact owned-unit publication context. This context reads only currently qualified file grants and their exact inventory URLs, preserving transport-equivalent URL aliases without borrowing another concurso's metadata. Conflicting supported dates remain unconfirmed instead of selecting an arbitrary date. The retained context contains the inventory date and mapped-field evidence; it does not manufacture a PDF publication date from its signature, download time or filename. This context is backend metadata in `ingestion_page_facts.payload.fact_context`, with no new browser control.

Changed publication metadata dirties the workspace projection and makes the bounded fact-refresh scan schedule reinterpretation of accepted pages. Projection ignores facts with an old fingerprint, including untouched later pages during an eight-page continuation, and rechecks the fingerprint before its atomic catalog commit. Fact checkpointing separately rejects a context that changed after parsing began. A changed context can revive an exhausted fact job once; unchanged inputs cannot repeatedly reset its attempts. Parser revision 6 refreshes older unpinned cached facts. The current derived page-fact payload is replaced after re-interpretation; original listing archives, discovery revisions, PDF versions and extracted page evidence remain retained.

The PostgreSQL-enabled fact/projection/admission/download/unit run reported `Ran 133 tests in 95.293s — OK`. The organizer/table/employment/publication chain reported `Ran 92 tests in 73.018s — OK (skipped=2)`; those two actual Docling-table cases were separately executed in the preceding dedicated-image receipt and their extraction code did not change here. Final focused fact-refresh tests reported `Ran 27 tests in 23.809s — OK`, including real official-record revision, transport-equivalent conflicting aliases, both stale-checkpoint boundaries, unknown-date recovery, partial refresh and bounded dead-job recovery. No download, resource version, extraction generation or physical CPU turn is added by the metadata correction test. `git diff --check` completed with no output.

The strongest alternative was advancing extraction/resource generations on every publication-metadata correction. It was rejected because unchanged PDF bytes and accepted text should be reused; only their date-dependent interpretation changed. This implementation adds no schema, dependency, GPU work or deployed service change. New organizer-reader acquisition, broader cross-page interpretation and the existing live-source/cutover gates remain open.

## Acquire an unknown banca's exact concurso reader

An inspected institutional concurso page can now enqueue `ingestion_organizer_acquire` when it explicitly identifies the banca's exact page. The existing ingestion-admission worker consumes this job; no new service or model is required. A cursor-based repair pass recovers missing jobs for selected v2 publishers, skips unselected/revoked links, and does not revive unchanged successful or exhausted work. Schema 29 adds the `(source_id,id)` organizer-link index for this scoped recovery query.

Acquisition registers the exact endpoint, retains the institution's archived link as discovery evidence, and approves only that endpoint through `archived_institution_concurso_link`. Scope comes from the verified parent institution, including its government level, power and geography. The proof retains the parent authority fingerprint, inspected link, record revision and exact relationship fingerprint. Parent rejection or changed evidence invalidates the derived authority. Administrator rejection is preserved, including a rejection arriving during the network request. Reader definitions cannot broaden the approved page into a host, sibling path or another query tenant; record application checks the exact endpoint too.

Legal authority and technical readability remain separate. One bounded 20-second request tests the existing generic `main` or `article` finite-page reader, requiring one heading and the expected edital identity. Response bytes, digest and available HTTP/browser provenance are archived. The ordinary bounded transport already supports the existing browser service for an empty JavaScript application shell when configured; this change preserves that rendered provenance. A shell that remains unreadable or a different edital cannot become a verified empty page. A missing/unsupported structure stays technically blocked. A pre-existing reader is preserved and must still satisfy the qualified namespace checks.

Endpoint insertion and deferral of periodic validation share one transaction, and authority approval also defers the reachability check. This prevents new-endpoint startup races with registry maintenance. The staged periodic template remains a finite exact-page reader, rather than a generic banca-wide document probe. Reader readiness and job acknowledgement commit together, with revision/lease checks preventing stale results from overwriting an administrator's change. Display labels retain the banca marker within the existing 160-character source contract.

The existing source-review screen now explains successful finite-page validation separately from unreadable structure/identity and links to the archived validation page. Required result arrays are supplied, so this new validation result does not break that screen. The engineering problem is recorded in `registry_sources.payload.protocol_validation` and `ingestion_reader_states`; no manual acquisition or retry button was added. Acquisition does **not** activate a source route or claim nationwide/historical coverage. The isolated chain test explicitly activates its endpoint cohort before listing, admission, cached inspection and document inventory, then verifies one canonical edition and one owned edital.

The PostgreSQL-enabled acquisition/organizer/authority/directory/ownership run reported `Ran 128 tests in 85.947s — OK`. The complete ingestion regression reported `Ran 718 tests in 358.442s — OK (skipped=3)`, with the same three dedicated Docling cases documented in the previous CPU-image receipt. The registry/worker/research command reported `Ran 39 tests in 21.035s — OK`; the later combined acquisition/registry/worker/research run reported `Ran 67 tests in 40.896s — OK`. The browser-client/acquisition command reported `Ran 34 tests in 26.613s — OK`, using a real local HTTP rendering-service fixture and the real scoped client, not a live Chromium or official-site canary. Final acquisition tests reported `Ran 28 tests in 24.474s — OK`. Schema-29 recovery assertions reported `Ran 2 tests in 1.944s — OK`, and final label/result-boundary checks reported `Ran 4 tests in 3.543s — OK`. Frontend verification reported `56` passing tests, zero failures, and `✓ built in 210ms`. These focused commands cover later receipt/UI refinements after the broad regression. `git diff --check` completed without output.

The strongest alternative was approving an organizer's entire host and crawling its national index. It was rejected because one institution's concurso link does not authorize unrelated concursos or tenants. The generic page recipe is deliberately narrower; unsupported structures still require engineering extensions and live source-family canaries. No dependencies, production images/routes, host settings or GPU services were changed. Controlled activation, broader protocol acquisition, integrated acceptance/browser/live-source gates and the remaining R3/R4 work are still incomplete.

## Workplace clause boundaries

Role workplace parsing now stops at a line break, so a later exam location, organizer address or experience requirement cannot supply the state of a job whose workplace is unspecified. The fact parser revision was incremented so existing saved page facts can be refreshed without downloading or extracting their documents again. A workplace wrapped onto a following line remains unresolved; municipality-to-state inference also remains unimplemented.

The isolated PostgreSQL-enabled role, assessment, table, facts, refresh and projection suite reported `Ran 92 tests in 55.001s` and `OK (skipped=2)`. The shell wrapper then exited with an error because `status` is read-only in zsh; the test runner's output above is its result. The two skipped cases are not verified by this run. The alternative of scanning across lines was rejected because it attributes unrelated fields to the job. This change has not been deployed.

## Municipality-only workplace evidence

An explicit workplace consisting of one municipality name can now establish its state when that name uniquely matches the imported municipality registry. Names are compared without case or accent differences. A name shared by more than one registry entry remains unconfirmed. The original page and passage remain attached as evidence. Municipality changes are part of the fact-policy fingerprint: the refresh worker can update and retract saved facts without downloading or extracting the PDF again. Lists of municipalities, extra text and workplace names wrapped across lines remain unresolved by this lookup.

The PostgreSQL-enabled role, fact refresh, fact extraction and projection run reported `Ran 70 tests in 51.621s` and `OK`, including addition of a unique municipality and its later ambiguity. A separate local run reported `Ran 11 tests in 0.011s` and `OK`. A local parsing benchmark processed 100 fixture pages using all 5,571 seed municipalities in 1.348 seconds; it does not measure database or end-to-end throughput. The alternative of choosing one matching municipality for an ambiguous name was rejected because it could assign a vacancy to the wrong state. This change is not deployed.

## Type-check the ingestion issue titles

The required frontend compiler check exposed an existing error in the ingestion-issues panel: `src/regional-settings.tsx(170,15): error TS2322: Type 'unknown' is not assignable to type 'ReactNode'.` That file and its API types were unchanged from `45b8a78`. The mixed inspection/file array now supplies a known display title for file rows before rendering, preserving each publication's title and the existing `Arquivo oficial` file label. The render regression asserts both labels. It does not cast an unknown value into a renderable type or weaken the API.

`npx --no-install tsc --noEmit` exited 0 with no output. The final frontend command reported `56` tests, `56` pass, `0` fail; the production build reported `✓ built in 407ms`. `git diff --check` completed without output. The last organizer rejection/recovery assertions also reported `Ran 2 tests in 1.888s — OK`, confirming that handled success clears an obsolete worker error while administrator rejection remains stored. No runtime deployment was performed.

## Explicit multi-row vacancy headers

Retained Docling tables now support explicitly marked header rows, including merged Cargo/Especialidade and Vagas/quota headers. Header depth is bounded to eight rows and citations retain header indexes and original cell coordinates. Ordinary data rows cannot become inferred headers; unknown numeric subcolumns cannot supply a vacancy count. Fact parser revision 9 refreshes retained accepted pages without extracting them again. Cross-page header continuation is not implemented by this change.

The PostgreSQL-enabled table/role/fact-refresh suite reported `Ran 61 tests in 31.398s` and `OK (skipped=2)`. Those two actual Docling tests then ran offline in the existing CPU image with two CPUs, four GiB RAM and the read-only model volume: `Ran 2 tests in 33.870s`, `OK`. Tesseract reported sparse-region orientation warnings and Docling emitted an existing deprecation warning; the table and employment assertions passed. Inferring header depth from words alone was rejected because ordinary job rows may contain the same terms. This change is local and not deployed.

## Proven association merge permissions and lock order

Merging verified duplicate editions now writes the canonical workspace row ID into retained document permissions, even when an imported payload omits or misstates its ID. Discovery records are locked before the admission pool and workspace rows, matching the permission/admission order. The record-key plan is checked again after taking the pool; a newly bound record requires a clean retry rather than acquiring more record locks under the pool. Schema 31 adds a supporting workspace/record index. These changes preserve proven ownership, rather than reconstructing missing legacy proof.

The independent PostgreSQL lock regression reproduced `psycopg.errors.DeadlockDetected` before correction. The later binding regression also failed before its fix. Final SQLite/PostgreSQL merge verification reported `Ran 24 tests in 8.166s`, `OK`, including real official-grant application, old-worker fencing, independent provenance and both lock-order boundaries. Serializing every permission check through the global admission pool was rejected because it unnecessarily serializes unrelated document work. No migration or deployment has been run against production.

## Finite CMS organizer reader acquisition

Organizer acquisition can now derive readers for a unique section or a class-scoped div and an explicit h1/h2/h3 edital heading. Listing, inspection and document boundaries must use the same selector. Conflicting editais, repeated classes and hidden duplicate scopes cannot widen the reader. The CPU inspection path now respects the declared title level. Acquisition policy 2 permits a bounded recheck of endpoints blocked under the older reader policy; unchanged completed work does not repeat.

The final organizer-acquisition/inspection SQLite and PostgreSQL run reported `Ran 65 tests in 50.433s`, `OK`; the policy-upgrade regression reported `Ran 2 tests in 1.863s`, `OK`. The full CMS fixture carries its owned edital into the resource inventory. An earlier broad run encountered exhausted test-database tmpfs and exposed two downstream selector/title defects; the defects were corrected and the focused suite above reran successfully. Arbitrary body-level extraction was rejected because it combines navigation and unrelated editions. ID-only layouts and arbitrary interactive protocols still require support; no live coverage or deployment is claimed.

## Shared publisher request admission and cooldowns

Schema 30 stores host reservations, request spacing and publisher cooldowns in PostgreSQL (SQLite in local tests). V2 ingestion and registry validation, discovery, coverage, repair and assessment workers share those reservations. One worker owns a host at a time and consecutive top-level HTTP requests are spaced by one second, including anonymous token calls. The existing disposable transport still enforces each request deadline and excludes database credentials and GPU visibility. Bounded reservations recover after worker loss; stale owners cannot clear another worker's reservation.

HTTP 429 and HTTP 503 with Retry-After retain a shared cooldown, accepting seconds or an HTTP date and bounding it to one hour. A 429 without a header defaults to 60 seconds; a 403 is not treated as rate limiting. Other hosts and archived CPU work remain independent. Candidate inspection reserves host capacity before spending its page budget; resource downloads do so before creating a fetch execution. Waiting workers return `waiting_publisher`, retaining their existing failure allowance. The reason and next attempt are stored in `worker_jobs.last_error` and `available_at`; the worker retries when due. There is no dedicated publisher-wait browser badge in this change. The scope does not change legacy collection lanes or the browser service's internal asset scheduling.

The PostgreSQL-enabled request-control/deadline/download/inspection/listing run reported `Ran 95 tests in 44.893s`, `OK`. It exercises simultaneous first reservations, shared cooldowns, lease loss, stale release, and unchanged inspection/download budgets. Review identified that registry maintenance could bypass ingestion limits; the scope was extended and a real validation-worker regression added. The final HTTP/deadline/durable-worker/discovery/repair/assessment run reported `Ran 95 tests in 46.590s`, `OK`, covering that extension on SQLite and PostgreSQL. Throttling only inside the isolated transport child was rejected because it would require database credentials or a separate admission broker there. No packages, GPU settings or running bare-metal services changed.

## Parallel implementation regression receipt

Three agents independently implemented table interpretation, organizer readers and proven merge safety; the main thread implemented shared request control and reviewed integration. The full PostgreSQL-enabled ingestion run reported `Ran 782 tests in 401.116s`, `OK (skipped=3)`. Its three dependency-specific cases were separately verified in the offline CPU image: `Ran 2 tests in 33.870s`, `OK`, and `Ran 1 test in 16.286s`, `OK`. The broad run preceded the final registry scope extension; the 95-test follow-up above covers that change. The collector regression reported `Ran 330 tests in 3.206s`, `OK`. An earlier parallel run exhausted only the isolated test PostgreSQL tmpfs; that test container was restarted and subsequent PostgreSQL suites ran sequentially. These receipts describe local fixtures, not live official-source or browser coverage.

This batch supplies partial evidence for ID-02/04/06/07, SRC-04/05/07, ENUM-01/02, QUEUE-06/07/10/12, PROC-01/06 and MIG-02. It does not satisfy each entire acceptance ID. Remaining release gates include cross-page interpretation with document/act ownership, the account-selection-only integrated chain, an identical-input cost/recall comparison, independently enumerated official canaries, actual browser checks, a restored deployment baseline and full migration/rollback rehearsal before controlled activation. No production route has been activated.

## Explicit adjacent-page vacancy continuation

Fact parser revision 10 recognizes an explicitly continued vacancy table using the preceding physical page's verified header. Both accepted pages must belong to the same owned document, the table widths must match, and the preceding table must itself establish vacancies. Contradictory headers and syllabus sections prevent inheritance. Citations retain the header on its actual page and each role row on its own page. This does not implement arbitrary prose continuation, inheritance across several headerless pages or layout borrowing across isolated gazette acts.

Dependency tokens include the current and predecessor payload/validation. A changed or newly accepted header invalidates retained facts without another download or extraction. Tokens are checked again at fact and catalog commit; the projection cursor preserves replacement stages on the same page, and stale facts still consume its read budget. Exhausted jobs revive only for changed observed dependencies or policy/context, not another unchanged repair tick.

The final focused SQLite/PostgreSQL run reported `Ran 116 tests in 88.363s`, `OK (skipped=2)`. Independent review caught and corrected a PostgreSQL LIKE-placeholder error, an inherited-header citation on the wrong page, failed-job dependency recovery and stale-fact budget accounting. Blindly carrying headers into the following page was rejected because adjacent gazette acts and unrelated tables can share the same bytes. This implementation is local; deployed code remains the compatibility release identified above.

## Context-qualified incremental container work

Schema 32 retains a separate context marker for each container scan. A completed scan can supply unchanged owned-link decisions to a later inspection only when reader, authority, identity and processing scope remain equivalent. Every reused grant receives the current inspection digest, ordinal and record revision; unknown relationships and organizer endpoints are requalified. Reuse reads at most 512 links and does not lock several shared resource rows together. Only new or revised decisions consume the sixteen-link turn budget.

The upgrade path atomically hands an unqualified partial scan to one new qualified scan. Its old forensic decisions and attempts remain stored; an injected acknowledgement failure rolls back the new scan and job together. Cosmetic publisher validation and workspace metadata do not change the permission fingerprint. An actual legal scope change does.

The final SQLite/PostgreSQL container, reuse and incremental replay run reported `Ran 43 tests in 51.752s`, `OK`. The 32-unchanged-plus-one-new-link regression now completes the new inspection in one turn while refreshing all ownership proofs. Reusing decisions without refreshing evidence was rejected because later permission checks require the current official relationship, not a stale digest. These changes remain local, not deployed or activated.

The [archived cost replay](ingestion-v2-cost-benchmark.json) compares eager and coalesced execution of the current engine on identical synthetic inputs. PostgreSQL retained all 100 raw revisions and 10,000 provenance edges in both cases; native extractions/reconciliations fell from 100 to one. Its measured wall times were 25.259 seconds and 3.567 seconds. This is neither a historical legacy comparison nor an end-to-end catalog-recall or production ETA measurement.

## Account-to-catalog integration fixtures

The new `test_ingestion_integrated_release` module reported `Ran 12 tests in 35.150s`, `OK`, using SQLite and PostgreSQL. It saves/reloads account selections, runs deterministic discovery and actual native PDF extraction, applies catalog decisions, verifies detail/chat access, and keeps private account data isolated. Separate scenarios acquire an organizer reader through an institution, retain missing directory rows/readers, expose publisher cooldown without spending retries, handle A → B → A content and an expired worker, and rerun with renamed institution/host/state/notice identities. External transport and model access are the mocked boundaries.

These are integrated fixture scenarios, not the complete §7 combined gate. They do not yet combine a paginated newly discovered institutional reader, organizer listing, PDF-only gazette, pending supplementary inventory and a merge during active work in one asserted chain. Independently enumerated live official canaries, actual browser acceptance and controlled cohort migration/rollback also remain required before v2 activation. Splitting these assertions into the existing domain tests alone was rejected because it would miss wiring failures between account scope, worker dispatch, stored evidence and publication. This test module is local only.

## Merged local checkpoint after compatibility deployment

At `f325c28`, PostgreSQL-enabled `python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -q` reported `Ran 852 tests in 599.380s`, `OK (skipped=3)`. The three Docling-dependent cases then reported `Ran 3 tests in 67.766s`, `OK`, in the existing offline CPU image, limited to two CPUs/four GiB RAM with no GPU access. Existing sparse-region OCR and Docling deprecation warnings were emitted. `git diff --check` passed.

This checkpoint covers the committed continuation, incremental-container and account-chain changes. It precedes the subsequently reproduced signed-scope handoff and unknown-institution reader-acquisition fixes; those require their own results below. The new directory-reader reproduction was added after test discovery and is not counted in these 852 cases. No package was added and none of these later local changes has been deployed or activated.

## Resume container inventory after projection changes scope

A real worker-chain regression reproduced a seventeen-link container whose first sixteen links were inventoried before native PDF facts finalized the concurso. Projection changed the processing scope; the next container job was superseded, unchanged listing admission did not restart it, and the last homologation link remained uncollected.

Container inventory now revalidates scope at every link turn and its final checkpoint. A mismatch atomically requests one current-scope scan and acknowledges the old job, preserving its forensic rows and retry history. It also replaces untouched scans instead of changing their fingerprint in place, keeping scan identity correct across A → B → A scope transitions. Current record, authority, inspection, route and lease checks still apply.

The final repository run reported `Ran 52 tests in 58.355s`, `OK`, with SQLite and PostgreSQL. Cases include actual native extraction/facts/finalized projection, a scope change between preflight and a turn, finalization's remaining legal update, acknowledgement rollback, unchanged excluded metadata and scope reversion. Independently reviewed candidate and applied files matched byte-for-byte. Updating the old scan's fingerprint was rejected because later scope reversions could incorrectly reuse a scan completed under another context. This fix is local only.

## New publisher channels still require controlled activation

A separate real SQLite research/dispatcher audit acquired an approved, technically ready organizer and automatically selected it for the account. The dispatcher correctly created zero listing requests for that new publisher channel: it had no activated source route. The account status API retained a route-related block. `source_owner` automatically inherits aliases only within an already activated channel; it does not use a parent institution's authority to bypass a new channel's rollout gate.

This is the existing R5 activation policy, not the reader-acquisition defect above. Engineering must run the finite official canary/independent expected-set comparison and existing cohort preview/apply procedure before activating a new channel. Account users do not supply URLs or approve source JSON. Explicit legacy, paused and shadow routes and shared-resource epochs must remain authoritative. Automating this technical activation procedure is distinct from trusting a new domain merely because it was discovered. The audit changed no production route or data.

## Acquire supported readers for newly discovered institutions

A directory → actual validation-worker regression initially failed with `navigation_only` instead of `enumeration_ready`. Newly approved institutions had no typed recipe, and generic validation could only install an untyped navigation reader. Validator policy 7 now acquires a bounded supported HTML format: one visible main listing, article cards with one explicit heading/primary link, and observed safe continuation controls. It follows a unique visible institutional Concursos menu link within the evidenced namespace. This is a reusable structural protocol, not a claim to understand every institutional CMS.

The probe reads at most three listing pages within its deadline. A usable sampled reader can become ready while its receipt remains incomplete and carries the next cursor. Actual listing enumeration alone establishes coverage; an unseen end marker is never invented. When observed, a main-scoped terminal selector is bound to its literal text through the optional declarative `end_text` constraint. Reusing that selector for loading/error text cannot certify completion. Existing recipes without this optional constraint keep their previous contract.

Requests, permitted observed final URLs and actual transport metadata are retained separately. Acquisition resolves relative links against its observed response base, preserves the institution's authority URL, rejects sibling namespaces/competing tenants and leaves conflicting browser/HTTP bases unresolved. It ignores hidden/footer navigation, preserves existing typed recipes, and leaves publication dates unknown rather than interpreting unqualified HTML times as original publication dates. Raw card text and archived evidence remain available. The separate actual-enumerator redirect correction is tracked below; acquisition's redirect assertions alone do not certify that path.

The final PostgreSQL-enabled acquisition/discovery/review/repair/control/listing/directory/organizer/account-chain run reported `Ran 209 tests in 126.112s`, `OK`, with no skips. Collector regression reported `Ran 330 tests in 2.892s`, `OK`; `git diff --check` passed. Independent review drove the capability/coverage separation, literal terminal binding, navigation visibility, transport bases and date policy. Requiring full pagination within the probe was rejected because it would block every supported listing longer than three pages. Source-specific default recipes were rejected because new users and institutions must not depend on hardcoded geography or banca adapters. This is backend/worker functionality with no new browser controls, and remains local only.

## Observed listing bases through collection and archived admission

The actual typed listing worker reproduced the same redirect defect beyond acquisition: it parsed relative record and next links against the requested URL instead of the verified response URL. That could produce the wrong target or a namespace failure before admission.

Typed HTML/JSON collection now retains requested URLs separately while parsing against the observed permitted response base. The page receipt and immutable record evidence use the same observed URL, so archived authority/admission replay resolves the same links. Request cursors remain unchanged; subsequent cursor targets use the correctly resolved continuation. Invalid, insecure, outside-namespace or conflicting HTTP/browser bases are rejected, and browser-only evidence never invents an HTTP status.

The PostgreSQL-enabled redirect/listing/admission/directory/source-owner run reported `Ran 115 tests in 55.309s`, `OK`; collector regression reported `Ran 330 tests in 3.634s`, `OK`. Assertions include actual HTML admission and a two-page JSON listing whose archived records both admit and whose coverage reaches `bounded_complete`. Independent review found no further blocker. Changing only the parser base was rejected because archived replay would still use the wrong evidence URL. Form-specific session protocols are not expanded by this change. It remains local only.

## Connected acquired-reader and stored-content gate

Commit `2cfdc06` supports exact declarative attribute predicates and preserves an explicitly marked `hiringOrganization` field inside institutional cards. It does not substitute the publisher for the employer. Removed, conflicting or foreign declarations remain unresolved. The acquired-reader/connected run reported `Ran 40 tests in 43.736s`, `OK`; the collector regression reported `Ran 330 tests in 3.308s`, `OK`.

The expanded connected fixture then reported `Ran 2 tests in 21.144s`, `OK`, across SQLite and PostgreSQL. One chain combines an unknown institutional reader, two listing pages, a scoped organizer, native PDFs, blocked/pending gazette work, separate isolated acts, preliminary and excluded candidates, lease reclamation and unchanged/A → B → A resource refresh. Supplementary work remains pending without preventing essential catalog publication. Technical source-cohort activation is explicit fixture setup, not an automatically accepted new publisher. Active provisional-merge concurrency is still tested separately rather than inside this chain.

The amendment replay exposed a defect: container attachments discarded publication metadata. Its undated amendment therefore remained preliminary with `conflicting_official_events`; a passing conservative assertion did not prove dated amendment ordering. Commit `677687c` implements the scoped correction recorded below. Copying nearby prose or the parent edition date was rejected because neither proves the attachment's publication date.

## Account-scoped coverage and browser catalog contract

Commit `d977877` adds separate v2 metrics to coverage and collection status. It counts selected records, canonical workspaces, distinct files, processing associations and catalog projection requests without merging legacy tables into those totals. Listing receipts are restricted to the selected scope, current reader revision and current requested windows. Gazette indexing remains a separate stage. The final SQLite/PostgreSQL command reported `Ran 18 tests in 18.358s`, `OK`, including account isolation and shared-file deduplication. This API change remains local.

An isolated browser on port 5181, backed by the actual API over synthetic ingestion data on port 18742, reproduced a blank catalog: the frontend rejected valid v2 details because it required legacy opening-document metadata. Commit `a7bd538` validates a distinct version-2 contract and renders cited roles while leaving unknown opening, organizer and diary metadata explicit. The browser subsequently displayed the two active fixture concursos, preliminary documents and the disabled-agent state. Frontend verification reported `61` tests passed, `0` failed; build and TypeScript checks exited 0. This fixture does not access the user's production account or GPUs. Coverage UI integration and final browser verification are recorded separately when complete.

Commit `7d75682` connects the new coverage response to a separately labeled browser panel. Actual synthetic API output is retained as a frontend contract fixture. The browser displayed one selected v2 source, six observed records, five workspaces and five downloaded files alongside two confirmed active catalog items and one preliminary item. Expanding the source showed separate recent/historical periods and scoped enumeration receipts; legacy counters remained collapsed. These different counts are intentionally not added together. The [browser screenshot](ingestion-v2-browser-coverage.jpg) records this synthetic test, not production coverage.

Final frontend verification reported `67` tests passed, `0` failed, production build `105 ms`, and TypeScript exit 0. Review corrected stage labels so indexing and candidate processing cannot be presented as listing enumeration. Distinct sibling keys also remove the reproduced duplicate-key warning; the browser log contained only the older warnings and no new warning after reload. Combining both pipelines' counters was rejected because their tables describe different units. This browser/API integration remains local and is not part of the deployed compatibility image.

Commit `826f422` additionally separates stored active, preliminary, excluded and undecided workspace totals. These are selected-source workspace decisions, not the number of opportunities after account catalog filters. It normalizes the schema's zero publication timestamp to unpublished rather than displaying January 1970. The final PostgreSQL-enabled coverage run reported `Ran 20 tests in 24.024s`, `OK`; frontend verification reported `68` passed, `0` failed, build `111 ms`, and TypeScript exit 0. Independent review found no blocker. Counting only published catalog items was rejected because preliminary and excluded workspaces are absent from that table.

## Configured transport versus independent diagnostics

A credential-free disposable container on the bare metal used the deployed `collectors.sources.fetch` against the CEFET official root on 2026-11-05. It returned verified HTTPS 200, 53,255 bytes, SHA-256 `b258422e3486b5da0f8c35102142d1865a0612753f07be3c1d1ecc7a963043f8`, in 0.377 seconds. The existing supplemental certificate bundle was used with hostname/root verification intact. No GPU, database credentials or production volume was attached. Earlier standalone curl certificate failure and local-Mac denial responses do not prove that this configured collector cannot access the source. This root response alone does not prove edition enumeration or catalog recall.

## Current attachment dates and ownership

Commit `677687c` binds attachment dates only to explicit `time[itemprop=datePublished][datetime]` metadata inside the anchor or its nearest single-link article/list/table row. Missing, malformed, ambiguous or changed semantics remain unknown. Relevant link metadata participates in record revisions; changing or removing a date therefore refreshes facts without treating every unrelated HTML byte change as new evidence. Independent current grants retain separate publication proofs, so one source cannot overwrite a contradictory date from another. Duplicate same-URL links and reuse refresh the complete current proof set. A dated retificação now establishes chronology; an undated or contradictory one remains preliminary.

The date/context/connected/fact-refresh/inspection/reuse SQLite/PostgreSQL run reported `Ran 90 tests in 116.519s`, `OK`. Collector regression reported `Ran 330 tests in 2.992s`, `OK`; the final metadata-boundary subset reported `Ran 4 tests in 0.005s`, `OK`. Independent review found no blocker. A last-writer date stored only in document inventory was rejected because it loses conflicting and removed evidence.

The same attachment-proof correction restricts subordinate document sections. FAQ/legal references cannot inherit ownership from the page-wide edital heading. Explicit daily-journal references remain unresolved until isolated-act ownership is proved; a linked whole Diário cannot become a whole-concurso document. The current rule is rechecked before download, stored-text access and application, including old queued/leased work. Rescanning deactivates only the obsolete inspected grant and requests a new catalog projection; independent valid proof and archived facts remain stored. Container decision policy 2 prevents reuse of the older decisions.

The final ownership/container/reuse/merge SQLite/PostgreSQL run reported `Ran 93 tests in 83.977s`, `OK`, with no skips. It includes a workspace-before-grant lock barrier, existing merge lock tests, in-flight download fencing and active facts retracting to a preliminary decision. Bumping a policy constant alone was insufficient for idle completed scans; automatic bounded requalification is a separate producer below. Trusting every PDF on an official concurso page was rejected because the actual page links general legislation and salary references too.

The separate actual CPU smoke reported `Ran 3 tests in 57.640s`, `OK`, with networking disabled, two CPUs, four GiB RAM and no GPU devices. Sparse-region Tesseract orientation warnings and an existing Docling deprecation warning were emitted; the assertions passed.

## Original official HTML replay and remaining canary limits

Commits `12e010e`, `1a5cbaf` and `9d0dcd2` retain and replay hash-verified original ALMG HTML, independently enumerating the finite edition navigation before comparing Dentro output. Actual scoped inspection—not raw HTML inference—showed one unique heading and one edital. The real rejection was singular-only vocabulary: `Concursos Públicos` did not match `concurso público`. The two-line plural correction retained the existing ambiguity checks; its focused SQLite/PostgreSQL run reported `Ran 69 tests in 40.167s`, `OK`. Adding a new title-selector protocol was rejected after the actual projection proved unnecessary.

The final original-byte canary reported `Ran 4 tests in 12.738s`, `OK`, with SQLite and PostgreSQL. The historical-window chain retained and provisionally admitted exactly the expected `1/2022`, verified inspection, and examined all 336 links in 21 bounded turns. One consolidated edital has an active grant and inventory entry; twelve Diário link occurrences require isolated-unit proof and two FAQ references remain unresolved. The real fetch worker reached the exact permitted consolidated-edital URL before an intentional transport stop. Zero downloaded versions/associations in this replay means download was not performed, not that provisional identity forbids it.

The [canary artifact](ingestion-v2-official-canary-preparation.json) retains execution times, window, original hashes, runtime hashes, expected/actual sets and earlier failed observations. This uses an explicit test-only recipe, not proof of automatic reader acquisition for that live layout. Employer, original date, workplace, lifecycle, publication pagination and PDF act contents remain unverified by this replay. It does not pass the complete source-family canary gate or authorize cutover; the other required official canaries remain outstanding.

## Automatic requalification of idle completed inventories

Commit `0ccc729` adds a bounded scheduler producer for completed container scans whose current ownership signature is missing. It rotates one global ordered cursor across the selected sources, resolves current archived evidence and rechecks record, authority and route ownership before atomically requesting a new scan and dirty projection. An existing current-signature ready, completed or exhausted job is left untouched. A 501-source regression prevents the first source batch from starving later sources; separate per-batch cursor wrapping was rejected after review reproduced that defect.

Schema 33 adds one archive-recovery gap per source/record/revision, retaining the affected scan and a scope index. Missing, unreadable, oversized or hash-mismatched archive bytes produce a typed boundary error; invalid keys/private namespace escapes and semantic replay errors retain their original validation behavior. A broken archive is recorded without stopping healthy records. Successful recovery clears the exact current gap. Account status returns a fixed reason and at most twenty selected-source/current-record examples, without private filesystem paths.

The existing browser incomplete-reading disclosure now explains an absent/corrupt original, names engineering recovery as the action and states that other records continue. It preserves older API compatibility and validates the new optional issue fields. The final producer/archive/status/permission/reuse SQLite/PostgreSQL run reported `Ran 76 tests in 71.935s`, `OK`; collector regression reported `Ran 330 tests in 2.891s`, `OK`. Frontend verification reported `71` passed, `0` failed, build `271 ms`, TypeScript exit 0 and a clean diff check. Independent review found no further blocker. Forcing every unchanged listing back through inspection was rejected because it repeats completed work rather than repairing changed policy inputs.

The isolated browser/API fixture was restarted with schema 33 and one explicitly seeded synthetic archive-gap row. Its disclosure showed the affected source/concurso, source link, last check, missing/corrupt-file explanation and engineering action while both active catalog entries remained visible. The [archive-gap screenshot](ingestion-v2-browser-archive-gap.jpg) records that rendering check. Actual archive corruption/isolation/recovery is exercised by the separate producer tests, not by this browser seed. No production evidence was removed or corrupted.

The final broad PostgreSQL-enabled ingestion regression was interrupted at the user's pause request; it has no passing final result. Its local log is `/tmp/dentro-final-ingestion-regression.log`. A subsequent read-only reproduction found that an old-policy `ready` scan with an exhausted job is omitted by the completed-only repair selector. At that pause, the narrow correction remained unimplemented; the [resume checkpoint](ingestion-v2-resume.md) records the paired regressions to add. Final frontend verification after translating known reader failures reported `72` passed, zero failures/skips, build `244 ms` and TypeScript exit 0. This is local schema/code only; production remains on schema 31/application `3dc6d9d`, with no activated v2 route.

## Resumed exhausted-scan correction

Commit `634e3df` includes unfinished `ready` inventories in bounded policy repair. The new regression first reproduced `AssertionError: 0 != 1`: an exhausted old-policy scan received no replacement. After correction, the SQLite/PostgreSQL refresh/reuse suite reported `Ran 52 tests in 63.189s`, `OK`. A paired current-policy test retains the exhausted job and its attempt budget; repeated dispatch creates only one replacement for changed policy inputs.

Independent review found no blocker in cursor fairness, retry preservation or duplicate prevention. Selecting only ready scans whose jobs are dead was rejected because queued or orphaned old-policy scans may also need requalification; the existing signature/digest check already protects unchanged work. The broad regression is rerunning against the resumed backend checkpoint. No deployed route or GPU service was changed.

## Opt-in CPU worker deployment configuration

Commit `a5d0c8f` adds five dedicated, CPU-only ingestion workers behind the `ingestion-v2` Compose profile. Listing, admission, downloads, native/OCR extraction and layout have separate bounded queues and container limits. The merged configuration leaves every existing service, volume and network unchanged; it introduces no public port, GPU device, image build or package. The shared database admission limit remains two physical processing turns.

The host Compose contract reported `Ran 5 tests in 0.681s`, `OK`. The collector-image suite reported 335 tests with five Compose checks skipped because Docker CLI is unavailable inside that test image; those same five checks passed separately on the host. The dedicated deployment instructions require explicit service names and preserve the installed project/environment/overrides. This configuration is committed locally and has not been activated on the bare metal. Automatically starting the entire Compose project was rejected because unrelated service states must remain unchanged.

## Resumed broad regression and connected merge gate

The resumed full PostgreSQL-enabled discovery reported `Ran 989 tests in 705.989s`, `FAILED (errors=2, skipped=3)`. Both errors were the incremental benchmark fixture on SQLite/PostgreSQL: a manually cloned new link retained the first link's `publication_evidence.link_literal`, so the production boundary correctly rejected it. Commit `c100621` makes the fixture replay `inspect_page` against its actual changed HTML instead of synthesizing contradictory proof. Its unchanged incremental assertions passed: `Ran 2 tests in 2.684s`, `OK`. This corrects test input; the full discovery result itself remains failed until rerun.

Commit `878d0e1` adds the connected merge test following actual account/directory/reader validation, pagination, one shared stored PDF, a real supervised native CPU process held after producing pinned output, lease expiry/reclaim on an independent connection, and automatic revision-driven alias merge. Both stale worker tokens return `lease_lost` before any page/applied generation is committed. Fresh canonical work produces one catalog/snapshot/detail/chat entry, one live association/raw version, both provenance paths and isolated private profiles. Native article IDs and literal original-opening attributes use explicitly declared existing reader fields before first enumeration; this is not proof of automatic field discovery.

The connected merge, original-byte CEFET and cost replay modules passed together on SQLite/PostgreSQL: `Ran 8 tests in 50.656s`, `OK`. The CEFET canary documents a bounded seven-edition technical menu subset and successful original transport, while actual reader acquisition remains `navigation_only`; it does not claim institution-wide completeness or verified homologation. Production application/schema/routes and shared GPU services remain unchanged.

Independent review found no blocker in the corrected attachment replay, active-merge fixture or bounded original-byte CEFET canary. Manually repairing copied link proof was rejected because it can drift from archived bytes again. The combined merge fixture explicitly verifies the merge job, canonical binding and provenance as well as lease loss; expiry alone is not its merge assertion. It remains one connected subgate, not a claim that every §7 scenario or official source-family gate is complete.

## Current-schema migration and same-chain release fixture

Commit `9ef9e7a` adds a synthetic populated current-schema CLI rehearsal: `Ran 2 tests in 4.249s`, `OK`, on SQLite and PostgreSQL without skips. It migrates ambiguous legacy references without inventing ownership, retires only journalled pre-fence jobs, fences actual running publisher/projection jobs, publishes restored content under a higher catalog revision, and resumes accepted facts without additional extraction, pages, versions or CPU turns. Private file/path ownership, post-checkpoint profile changes, saved IDs, original synthetic archive bytes and unrelated catalog content survive. Root review found no blocker; separate domain tests alone were rejected as insufficient wiring evidence. The [receipt](ingestion-v2-synthetic-populated-rollback.json) explicitly does not claim a latest production-copy upgrade, scale/shadow comparison, browser acceptance or scheduled-cycle cutover.

Commit `ff75a3e` extends the existing §7 connected fixture with the live duplicate merge inside the same account/directory/institution/organizer/gazette workflow. It holds a real pinned native result, updates a stable native record with explicit issuer evidence, expires/reclaims its lease, applies the automatically queued merge and rejects both stale results before continuing the existing exact lifecycle, dependency, pending-document, amendment/reversion, catalog/detail/chat and privacy assertions. First pre-merge scans retain strict outcome assertions; only later scans may perform the evidenced alias handoff. Explicit native-ID protocol bootstrap is revalidated, not claimed automatically inferred.

The tightened same-chain gate reported `Ran 2 tests in 45.759s`, `OK`, with SQLite/PostgreSQL and no skips. The preceding same-chain plus isolated merge modules reported `Ran 4 tests in 50.399s`, `OK`. Independent review found no blocker. Composing two independent fixture runs was rejected because it would not expose interactions inside the release chain. Passing this deterministic gate does not certify complete live official-source coverage or authorize production activation.

## Generic menu implementation and further official probes

Commit `20d97e1` adds a separate opt-in menu protocol, automatic acquisition from uniquely bounded literal concurso-purpose branches and stable native row identities. It preserves all roles, raw ancestor evidence, rejected links and unknown metadata without changing ordinary article/navigation parsing. Current-source validation now distinguishes positive typed reading capability from exact `pagination_unproven`; namespace, transport and structural failures remain failures. The final focused run reported `Ran 124 tests in 78.960s`, `OK`, on SQLite/PostgreSQL without skips. The final receipt-only CEFET replay reported `Ran 2 tests in 1.411s`, `OK`. Independent review found no blocker; flat selectors were rejected because nested menu text can borrow parent/child context.

Root collector verification reported `Ran 335 tests in 3.342s`, `OK (skipped=5)`; the five host Compose tests separately reported `Ran 5 tests in 1.001s`, `OK`. These are distinct environments, not 335 unskipped collector executions. The immutable full-run snapshot is `20d97e1a92fcbcf00dc444dd5b1b6e3f808ac778`; its active log is `/tmp/dentro-ingestion-checkpoint-20d97e1.log`.

Commit `e62b194` captures three official TCE-MG HTML pages, each HTTP 200, preserving original hashes and the server's Latin-1 declaration against an incorrect UTF-8 meta tag. Independent finite inventory finds one literal numbered edition, not a complete institution denominator. Current acquisition cannot decode it; no lifecycle or IT eligibility is inferred from linked documents. The initial two-case SQLite replay passed; the [receipt](ingestion-v2-tce-canary.json) records the exact probes and unresolved gap.

Commit `57f244f` captures three official TRF6 HTML pages. An independently checked staff cohort contains one concurso and sixteen numbered publications. Actual current validation reaches no candidate because category-directory and singleton hub structure are unsupported. The SQLite replay, including independent-parser void/scope regression, reported `Ran 3 tests in 2.069s`, `OK`. The [receipt](ingestion-v2-trf6-canary.json) keeps HTML publication labels separate from unverified PDF extraction, workplace/IT facts, pipeline lifecycle and full historical completeness. No production state or GPU service changed.

### Resumed verification checkpoint — 2026-11-05

The immutable `20d97e1` regression log is `/tmp/dentro-ingestion-checkpoint-20d97e1.log`: `Ran 1011 tests in 803.058s` / `OK (skipped=3)`. This supersedes the earlier failed 989-test run only for the committed inputs in that snapshot. It is not evidence that the changing working tree or production has passed.

Banco Central's existing configured browser fallback rendered its official page in 5.08 seconds, returning 435,180 bytes. The unresolved problem is grouping its authorization and archive sections into independently proven concursos, not absence of a browser fallback. The replay records eight archive groups without claiming eight verified concursos; original raw-shell and rendered-page canaries remain separate. Commit `2dde61c` passed two deterministic tests in 0.047 seconds.

The pending browser-interface change exposes source-change and catalog-republication stages with automatic processing explained in Portuguese. After independent review corrected active-work wording for paused sources, commit `b651346` passed 75 tests (0 skipped), a 115 ms production build and TypeScript exit zero. These checks do not constitute an actual browser workflow acceptance test. Backend hierarchy and lead-PDF workers remain uncommitted; schema 34/35 storage and HTML repair are committed in `b89510e`; no production route or GPU service was changed.

### Archived HTML repair — committed local verification

Commit `b89510e` preserves byte-bound HTTP/browser decoding receipts through records, CPU inspection, semantic versions and permissions. Old interpretations are requalified from archived bytes using finite CPU jobs. Missing/corrupt archives retain account-scoped reasons; restored bytes permit one deterministic recovery episode rather than resetting unchanged failures. Duplicate public examples collapse while processing-stage totals remain intact. Guessing a Latin-1 interpretation without supporting evidence was rejected because it could change authoritative text silently.

The isolated encoding candidate passed `Ran 87 tests in 92.475s` / `OK` with PostgreSQL and no skips; its collector snapshot passed `Ran 346 tests in 3.853s` / `OK (skipped=5)`. Before the first commit, the inactive hierarchy foundation's outbox column was finalized as `input_fingerprint`; the exact final tree `6b759234e3e5c04eb8bf760bb1f453b89150545b` then passed `Ran 26 tests in 20.037s` / `OK` with PostgreSQL, including populated synthetic rollback and HTML recovery. The corresponding SQLite run passed 26 tests with 13 PostgreSQL skips. These focused results do not replace a final broad regression or a latest production-copy migration rehearsal. Production remains `3dc6d9d` / schema 31, verified again through read-only SSH.
