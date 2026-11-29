# Dentro refactor plan — layered public-data platform, concursos first

**Status:** proposal for Bruno's approval, 2026-11-27. Nothing in this plan is implemented. It is based on a read-only audit of every package under `rebuild/` and `tools/` (five independent reviewers plus an import-graph check) and on the coverage measurements of the same day.

## 1. Decision

Refactor `rebuild/` in place, one verified step at a time, while the preview keeps running. Do not start a new codebase.

**Strongest alternative considered:** a clean new repository that copies only the best modules. Rejected because:
- the live iaia and VPS databases (206 migrations), the deployed workers and the preview all depend on the current code;
- Dentro has already restarted twice (`backend/`, ingestion-v2, `rebuild/`) and each restart stopped product progress for weeks;
- most of the valuable code is already well designed but sits in the wrong place. Moving it is cheaper and safer than rewriting it.

## 2. Target architecture

Five layers plus shared foundations. A module may import only from its own layer or a lower one. A test enforces this rule (phase 3).

| Layer | Package | Holds | Must not contain |
|---|---|---|---|
| foundations | `core` | canonical JSON, digest, URL canonicalization, text normalization, dates, bounded subprocess | any domain term |
| foundations | `delivery` | signed host-to-host lanes: `wire`, `auth`, ordered receiver, outbox, private transport | catalog or account logic |
| foundations | `transport` | bounded public HTTPS (address pinning, size and time limits, source failures), digest-keyed body storage, PDF spooling (added 2026-11-28, phase 4.4) | publisher hosts or forms; any domain term |
| 1 | `registry` | IBGE geography, institutions, publishers, bancas, relationships with evidence, scope grammar, source discovery | concurso vocabulary |
| 2 | `acquisition` | transport, checkpoints and routes, one reader **per platform** plus profiles, schedules, content-addressed archive keyed by **document digest** | concurso regexes; `contest_id` |
| 3 | `extraction` | one page/region engine: native → layout → OCR → official copy → bounded vision, with checkpoints | concurso concepts; seeding from contests |
| 4 | `interpretation/<domain>` | act classification (model proposes, validator checks spans), then domain records. `concurso` first; `licitacao`, `contrato` later | transport or fetching |
| 5 | `product` | VPS API, accounts, catalog projection, consultation/RAG/MCP, web | fetching, extraction |
| — | `ops` | migrations, infra, launchers, operator CLIs, verification and browser scripts, investigation tools | anything imported by layers 1–5 |

A Diário page is fetched and extracted once. Each interpretation domain reads the same extracted acts, so contracts and spending later reuse layers 1–3 unchanged.

## 3. What the audit found

### Keep — the base of the new layers

| Target | Existing code | Why |
|---|---|---|
| `core` | `institutions/source.canonical/digest` (282 importers), `blind/handoff_html.normalized/dates` (185), `blind/handoff_trust.canonical_url` (80) | De-facto shared library. Five other modules redefine `canonical`/`digest` and should use one copy |
| `delivery` | `catalog/wire`, `auth`, `receiver.commit_in_order`, `delivery_outbox`; `accounts/private_transport`, `private_delivery` | One transaction for inbox, effect and cursor; HMAC bound to the request; already reused by accounts |
| `registry` | `geography/*`; `institutions/{source,normalize,sync,directory_html}`; `listings/scope_policy`; `listings/source_discovery_worker`, `source_url_registry`, `national_source_leads`; `inventory/pncp_*`, `organizers` | Capture without credentials → validate → atomic sync; policy-driven directory layouts |
| `acquisition` | `listings/store` and `range_store` (immutable, digest-checked checkpoints); `routes`; `daily_store`; `range_frontier`, `range_retry_pages`; `date_range.run/observe` (not its dispatcher); `range_http` core; `events/transport`; `blind/handoff_trust/transport/pdf_limits/durable`; `evidence/*` (content-addressed S3, verified on write and read); `reader_capture`, `reader_intake`; `dossier_original_archive` | Sound provenance and resumability |
| `acquisition` platforms | CIGA, SIGPub, DOM-ES, AMM-MT, AMM-MG, Assomasul, BA-IMAP, DiOE, court DSpace, DEJT, `range_local_diary`, `range_municipal_html`, `range_dated_pdf_archive`, `source_issue_calendar`, `weekly_journal`, DOU core (`range_dou`, `range_dou_pages`) | Already one reader per platform or format |
| `extraction` | `extraction/{queue,checkpoint,worker,execution,validation}` (the D2 engine); `native/*` (Poppler, Tesseract, RapidOCR, Docling, pixel crops); `repair/vision_gateway` and execution lease; `repair/scan_policy`; `listings/dossier_extraction_*` and `dossier_table_*` | Best-tested generic code in the repo |
| `interpretation/concurso` | `events/act_snapshots_evidence` (live lifecycle), `homologation_scope`, `lifecycle_document_scope`; `catalog/act_assembly`, `act_scope_policy`, `identity`, `role_matching`, `edition_opening_policy`; `listings/dossier_queue` | Pure, typed policy |
| `product` | `accounts/{store,security,router,validation}`; `catalog/api`, `catalog_browse`, `lifecycle_preview`, `lifecycle_preferences`; `consultation_model`, `consultation_evidence` (citation fence); `catalog/web` (the served UI) | Working product with clear threat model |
| `ops` | `migrations/migrate.py`, `infra/manage.py`, `infra/disk_budget.py`, `automation/*.compose.yaml`; `tools/opening_recall`, `score_opening_coverage`, `daily_listing_control`, `observe_public_openings` | Good tooling; the coverage tools are the refactor's regression gate |

### Adapt — right idea, wrong place or shape

- **Dispatchers branch on individual sources.** `listings/date_range._portal_inventory` (138 lines, 33 protocol branches) and `catalog/act_intake` (branches for SINJ, DOU/TRF6, TRF5, Unimontes, CIGA) become registries of platform adapters. `listings/daily.py` drops its hardcoded root IDs.
- **Concurso logic inside acquisition.** Concurso regexes sit in `range_content.PUBLICATION`, `range_member_archive`, `range_court_dates`, `range_handoff`, `blind/handoff*`, `clic_opening_documents` and `jmg_municipal_coverage`; `reader_act_evidence` calls 8 classifiers; and 58 acquisition modules import `events/act_snapshots_evidence`. These move to interpretation. Acquisition keeps every edition and act; screening happens afterwards.
- **Storage and extraction keyed by contest.** `dossier_original_archive`, `dossier_extraction_store` and migrations 0144/0163/0165/0169 use `contest_id` as part of a key. Re-key them by document digest.
- **Two extraction pipelines.** The D2 engine runs only Poppler on DOU page 1. The dossier cascade runs Poppler → Tesseract with its own tables and only starts after a concurso is identified. Docling and Qwen are reachable only from operator CLIs. Merge them into one engine with region-level claims and scheduled layout and vision steps.
- **Competing rule copies.** `contest_opening`, `handoff_contest_policy`, `act_identity_policy` (homologação part) and eight `reader_*_opening/correction` modules each re-implement opening or signature recognition, often tuned to one wording. Consolidate them into one opening recognizer and one act classifier, with the model proposing and the validator checking cited spans.
- **Per-publisher readers that a platform reader can absorb:**
  - Belo Horizonte, about 8 modules (`range_pbh_*`, `range_cmbh`, `daily_bh_gazette`…).
  - MG/SEPLAG and Unimontes (`range_mg_*`, `range_unimontes_active`, `range_department_*`).
  - TRF4, TRF5 and TRF6 (10 modules); TRT10 (2); TJMG (3).
  - Acre, Roraima and Tocantins (one shared state month-index reader).
  - The single-banca code for Cebraspe and IBGP inside `dossier_event_*` and `dossier_manifest`, which becomes per-banca adapters.
- **Private imports.** At least 140 imports of underscore-prefixed names across packages (81 in listings and 61 in catalog). These become explicit public functions in the owning module.
- **Import styles and images.**
  - Catalog runs with flat imports (`from wire import`), so the same file can load under two names.
  - `accounts` and `catalog` import each other in a cycle.
  - One Docker image serves both the VPS and iaia roles, and the VPS image copies all 76 catalog tests, the Playwright scripts and iaia interpretation modules.
  - Fix: one import style, one image per host, and only runtime modules in each image.
- **Misleading names in live paths.** Private-upload endpoints live under `/fixture/v1/...`; `storage/verify.py` is the production S3 client; `blind/` holds production transport.
- **Seed and investigation tools.** `tools/seed_*` (one per state Diário) collapse into one seeding CLI parameterized by platform.

### Retire — remove after confirming zero runtime use

Each item below had no production importer and no compose, cron or shell reference in the audit. Every removal is still re-checked at the time it is made (§5, phase 1).

- **Broken or unused data:** `listings/source_registry_seed.py` does not parse (line 37). `listings/municipal_diary_profiles.json` is referenced nowhere.
- **Superseded shell:** `rebuild/app/` (the B1.2 shell; the served UI is `catalog/web`).
- **Catalog:**
  - Policy modules: `lifecycle.py` (the live lifecycle is `events/act_snapshots_evidence`), `printed_registration`, `official_native_freshness`, `reviewed_allocation(_store)`, `municipal_finality_recheck`, `organizer_finality`.
  - One-off CLIs: `sinj_signed_intake`, `sei_signed_opening`, `reviewed_parent_batch`, `reviewed_organizer_opening`, `reviewed_mirror_opening`, `municipal_history_delivery`, `workplace_backfill`.
  - The synthetic `GET /api/catalog` lane and its drills.
- **Listings:** `ciga_open_data_binary`, `ciga_parent_projection`, `ciga_open_data_capture`, `recheck_ciga_openings`, `collective_choice_annex`, `collective_workplaces`, `dossier_counterparts`, `dossier_workplace_units`, `mg_municipal_archive_profiles`.
- **Single-case qualification code:**
  - `events/{run,runner,authorization,script_attachment}` with the TRF6/Receita policy JSONs, once `inventory` stops depending on `events/proof`.
  - `blind/{acquire_week,extract_pdfs,package_week,handoff_asmx}`, archived with the C blind-week evidence.
- **Qualification scripts out of production packages:** `infra/verify_native.py`; `storage/{interrupt,recovery,setup}.py`; every `verify_*` module (several import test modules from production code); the `*/run.py` launchers (merged into one ops launcher).
- **Tools:** the legacy `backend/` era tools (`audit_ingestion_coverage`, `benchmark_*`, `check_ingestion_sources`, `evaluate_pdf_model`, `rebalance_extraction`, `retry_truncated_vision`, `ingestion_workflow_fixture`…) retire together with `backend/`. The one-off GPU unlock scripts move to `ops/archive`.
- **Orphan tables:** `dentro_iaia_dossier_origin` and `dentro_iaia_member_channel_registry` have zero code references.

**Not retired now:**
- `backend/` and the legacy `frontend/` hold the path to existing private user data. They retire only after the private-data migration and rollback rehearsal (project-plan H3/I1).
- Git history stays as it is (no rewrite). From now on, large evidence binaries go to object storage with their hashes recorded in git; `docs/verification` is 125 MB today.

## 4. Decisions needed from Bruno

1. **Approve this plan and its phase order.**
2. **The external scout.** `listings/deepseek_scout` sends pending source routes to `api.deepseek.com`, `opencode.ai` and `agent.tinyfish.ai`. Keep it, pause it, or replace it with the local Qwen? The routes are public data, but the API credentials and costs are yours.
3. **Access for phase 0.** Claude cannot reach iaia from this session (SSH was blocked). Either allow read-only SSH to inventory the running services and cron entries, or run the inventory command yourself.
4. **Push to GitHub.** About 350 local commits are not on GitHub or iaia's git remote. Approve a push of the current branch before refactoring starts.
5. **The banca evidence rule** from [banca-first-discovery.md](banca-first-discovery.md) (phase 7).

## 5. Phases

Every phase ends with the same gates:
- (a) all tests pass in the local PostgreSQL container;
- (b) the import-layer test passes for the packages moved so far;
- (c) `python3 -m tools.catalog_snapshot --compare docs/verification/dentro-rebuild/evidence/catalog-snapshot-20261127.json` reports no missing or changed concursos (80 on 2026-11-27); any added concurso is explained;
- (d) recall on the [national answer key](../../verification/dentro-rebuild/evidence/national-opening-controls-20261127.json) is not lower;
- (e) the deployment runs from a tagged commit.

Phases 1–6 change structure and keep behavior. Phase 7 is the first that changes what the crawler finds.

### Phase 0 — Safety net (no code moves)
- Tag the current state. Record exactly which compose services, cron entries, image tags and directories run on iaia and the VPS. Today they run from about 38 temporary directories.
- Add a dependency manifest for `rebuild/`, pinned from the current images.
- Add one command that starts PostgreSQL 16 in Docker and runs the whole suite locally; Docker 24 is installed on the Mac. Record the baseline pass, skip and fail counts.
- Make `tools/opening_recall.py` and a catalog-replay check part of that command.
- Redeploy one worker from a tagged commit in a fixed directory, to prove the procedure.

**Done when** the suite runs with one command and every running iaia service can be named with its commit.

### Phase 1 — Remove the trash
- Delete or move the items in "Retire", one commit per group.
- Before each deletion, re-run the importer and compose/cron check and the full suite.
- Strip tests, verify scripts and iaia modules from the VPS image.

**Done when** the gates pass and the VPS image contains only runtime modules.

### Phase 2 — Foundations
- Create `core` with the single copy of canonical/digest/URL/text helpers, and point all importers at it.
- Create `delivery` from the catalog and accounts transport code, which breaks the accounts↔catalog cycle.
- Replace flat imports and `sys.path` insertions with package imports.
- Split the image per host.
- Rename live `/fixture/` endpoints and the storage client.

**Done when** there is one import style, no private cross-package imports in `core`/`delivery` users, and two images.

### Phase 3 — Layer boundary and mechanical moves
- Add an in-repo test (about 40 lines, AST-based, no new package) that fails when a module imports from a higher layer.
- Move kept modules into `registry`, `acquisition`, `extraction`, `interpretation/concurso`, `product` and `ops`, package by package, with no behavior change. Violations found during moves go on an explicit allow-list that each later phase shrinks.

**Done when** every module has a layer and the allow-list is the only exception list.

### Phase 4 — Acquisition by platform
- Replace the `date_range` and `act_intake` if-chains with adapter registries.
- Move per-publisher constants out of `range_http` into platform profiles.
- Remove concurso screening from acquisition; acquisition stores all editions and acts.
- Re-key archive and storage by document digest.
- Merge the two DOU intakes (`daily_dou_*`, `daily_edition_*`).
- Collapse per-publisher readers into platform readers with profiles, starting with BH, TRF4/5/6 and the state month-index readers.

**Done when** no acquisition module imports interpretation and the allow-list has no acquisition entries.

### Phase 5 — One extraction engine
- Extend the D2 engine to region claims and the full method chain: native → layout (Docling) → OCR → official copy → bounded Qwen.
- Merge the dossier cascade and its tables into it.
- Seed extraction by document, not by contest.
- Schedule the layout and vision steps with GPU admission that keeps Cisca and BH Maps intact.

**Done when** a mixed PDF replay (scan, table, split header) produces the same accepted spans as today with one engine, and an interrupted worker resumes without duplicate results.

### Phase 6 — Interpretation consolidation
- One act classifier: Qwen proposes the act type and fields; the validator requires every value to cite a span that exists in the extracted text.
- One opening recognizer, one lifecycle and one identity module replace the competing copies.
- Per-case policies (TRF6, EMATER, CIGA, Unimontes) become test fixtures, not code paths.
- Turn single-case tests into rule tests plus a shared replay suite.

**Done when** the concursos in the catalog snapshot replay unchanged and recall on the answer key is not lower.

### Phase 7 — Banca-first discovery
- Build [banca-first-discovery.md](banca-first-discovery.md) on the new layers, starting with the `selecao.net.br` platform reader.

**Done when** its own acceptance criteria are met, with recall measured on the current answer key and on a fresh sample.

### Phase 8 — Schema baseline and legacy retirement
- Add baseline support to `migrations/migrate.py`, and re-baseline the iaia schema per layer from a fully migrated database. Keep the seed rows from 0038/0052, decide on the NOT VALID checks (0080/0081), and drop the backfills.
- Retire `backend/` and the legacy `frontend/` after the private-data migration and rollback rehearsal.

**Done when** a fresh database built from the baseline matches the migrated schema, and the legacy authority is formally retired.

## 6. Later domains (only seams now)

No contract or spending features are built in this plan. The plan keeps the way open by:
- leaving registry, acquisition and extraction free of concurso terms (enforced by the layer test);
- giving the act classifier a domain-neutral output (act type, issuer, date, cited spans) that a `licitacao` or `contrato` module can consume;
- recording structured public sources as registry entries for later evaluation: PNCP (already read for bancas), Portal da Transparência, TCE open data, Querido Diário.

Before any domain that handles personal data (nomeações, servidores, suppliers who are people), write LGPD rules for what is stored, shown and retained.

## 7. Risks

- **Moving code can break live workers.** Mitigated by gates (c) and (e): replay the catalog and deploy from tags; move one package at a time.
- **Tests depend on retained evidence and environment variables.** 26 catalog tests skip without a DSN or evidence. Phase 0 records which tests actually ran, so a later "pass" is not an empty pass.
- **The coverage answer key is small and was used to design phase 7.** Re-sample from PCI before claiming national recall.
- **Scope creep during structural phases.** Phases 1–6 do not add crawler features; fixes found along the way are listed and scheduled, not slipped in.
