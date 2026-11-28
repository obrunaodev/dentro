# Refactor phase 3 — layer boundary, step by step

**Status:** step 3.1 committed 2026-11-28 as `60c1fecb` (not deployed). Step 3.2 committed 2026-11-28 as `8f641429` (not deployed). Step 3.3 committed 2026-11-28 (not deployed). Files are not moved in phase 3 (decided 2026-11-28), so phase 3 is complete. This note splits the phase-3 bullets of the [refactor plan](refactor-plan.md) into steps that can each be checked on their own.

## Steps

| Step | What changes | Files | Checked by |
|---|---|---|---|
| **3.1 layer map and test** | `rebuild/infra/layers.py` gives every module under `rebuild/` and `tools/` one of eight layers. `test_layers` fails when a module imports from a higher layer and the import is not on `layer_allow.json`, and also when an allow-list entry no longer occurs. Nothing moves and no runtime code changes | 1 module, 1 test, 1 generated allow-list | `infra.test_layers` passes locally and in the suite container |
| **3.2 assign `listings` modules** | 114 of the 252 non-test `listings` modules leave the `acquisition` default: 37 to `registry`, 18 to `extraction`, 58 to `interpretation`, 1 to `ops`. Each group's rule is in `LISTINGS` in `layers.py` and below. Map only | `layers.py`, allow-list | `infra.test_layers` passes locally and in the suite container; every listed name exists and appears once |
| **3.3 assign `catalog` modules** | 51 of the 102 non-test `catalog` modules leave the `product` default: 1 to `core`, 3 to `registry`, 38 to `interpretation` (5 of them already placed in 3.1), 9 to `ops`. Map only | `layers.py`, allow-list | as 3.2 |
| 3.4 physical moves | **Not done in phase 3** (decided 2026-11-28). Each module moves into its layer folder when phases 4–6 rewrite it; see below | | |

## How 3.1 assigns layers

The layers, lowest first: `core`, `delivery`, `registry`, `acquisition`, `extraction`, `interpretation`, `product`, `ops`. A module may import its own layer or a lower one. `ops` is last, so it may import anything, and nothing else may import it.

1. **By file name.** Every `tools/` module, every `run.py` and `verify.py` launcher, and every `test_*` and `verify_*` file is `ops`. Tests may set up databases and fixtures from any layer; production code must never import them.
2. **By override.** `MODULES` lists the modules the audit placed outside their package's layer (refactor plan, section 3). Examples: `listings/scope_policy` is `registry`; `listings/dossier_extraction_*` and `dossier_table_*` are `extraction`; `catalog/act_assembly` and `identity` are `interpretation`; `storage/sigv4` is `acquisition`, because the evidence archive and private uploads call it.
3. **By package.** `geography`, `institutions`, `publishers` and `inventory` are `registry`. `blind`, `evidence` and `listings` are `acquisition`. `extraction`, `native` and `repair` are `extraction`. `events` is `interpretation`. `catalog` and `accounts` are `product`. `infra`, `migrations`, `storage` and `automation` are `ops`.

One override from the plan was left out. The plan put `catalog/wire`, `auth`, `delivery_outbox` and `accounts/private_{transport,delivery}` in `delivery`, but step 2.2 found they hold catalog and account logic, so they stay `product`.

At commit `60c1fecb` the 900 modules were: 390 `ops`, 268 `acquisition`, 125 `product`, 61 `extraction`, 31 `registry`, 20 `interpretation`, 3 `core`, 2 `delivery`. (The first version of this note gave 120 `product` and 7 `delivery`; those counts were taken before the five `delivery` overrides were dropped.)

## What the allow-list held after 3.1

The allow-list held 165 imports that point upward, counted as distinct (importer, imported module) pairs.

| From → to | Pairs | What it means |
|---|---|---|
| acquisition → product | 48 | `listings` modules import `catalog` modules. Many of these are probably interpretation code on one side or the other; 3.2 and 3.3 will tell |
| acquisition → interpretation | 44 | 34 are `listings` modules importing `events` (the concurso vocabulary the plan says acquisition must lose in phase 4); 6 import the `catalog` interpretation modules (such as `act_assembly`), and 4 import `listings/dossier_queue` |
| acquisition → extraction | 40 | `listings` modules importing `native` (23), the `listings` dossier extraction and table modules (13) and `extraction` (4) |
| registry → acquisition | 27 | the four `listings` registry modules importing other `listings` code (23), and `inventory` importing `listings` (4) |
| registry → interpretation | 3 | `inventory/qualifications` and `report` import `events` |
| registry → ops | 2 | `institutions/directories` imports `REPO` and `RUNTIME` from its own launcher; `directory_store` imports `verify_directories` inside a function |
| interpretation → product | 1 | `catalog/role_matching` imports `accounts/validation` |

155 of the 165 come from `listings`, because 3.1 still treats all of `listings` as `acquisition`. That number is expected to change most in 3.2.

**What the test does not check:** imports written as bare names (`from sigv4 import ...` inside `storage`, some `tools` tests). Those packages are `ops`, so a missed import there cannot hide a violation by production code. The test also does not check for concurso terms in lower layers; that seam belongs to phases 4 and 5.

## Step 3.2: how `listings` modules were placed

A module is placed by what it produces, as its docstring states, not by whether it uses the network. Most `range_*` readers never fetch: they parse a `Response` and import only `SourceFailure` or size limits from `range_http`.

- **registry (37):** decides which publisher, route or issuer serves an institution or territory. Examples: `source_sigpub` (checks that an entity's dated search works on a shared SIGPub publisher), `member_channels`, `route_proof`, `deepseek_scout` (proposes source routes), `range_organizer_contract` (links an institution to its banca through PNCP).
- **extraction (18):** turns document bytes or pixels into text, regions, cells or glyphs. The `dossier_cell_*`, `dossier_glyph_*`, `dossier_table_*` and `dossier_extraction*` modules, `dossier_form_marks`, `dossier_header_artifacts`, `dossier_analysis_gpu` and `edition_scan_screening`.
- **interpretation (58):** decides what an already acquired act means for a concurso: opening, correction, homologação, roles, workplaces or events. Examples: the `reader_*_opening` and `reader_*_correction` recognizers, `faculty_*`, `collective_homologation`, `range_trf5_acts`, the dossier role and event modules, and the `scout_*` modules.
- **ops (1):** `recheck_ciga_openings`, an operator command that nothing imports and no host runs.
- **acquisition (138, unchanged):** reads a listing, calendar, archive or edition and returns editions, acts or documents, or keeps their checkpoints and schedules. This includes platform and per-publisher readers that still filter concurso wording, such as `daily_local_openings`, `range_unimontes_active` and `daily_edition`. Phase 4 removes those filters and merges the readers; until then the readers stay where phase 4 will work on them.

## What the allow-list held after 3.2

The allow-list grew from 165 to 231 pairs: 72 old entries disappeared and 138 new ones appeared. That is expected. A module that moves from `acquisition` to `registry` is now below the readers and the transport it calls.

| From → to | Pairs | Main targets |
|---|---|---|
| registry → acquisition | 83 | `range_http` (19), `range_content` (8), `runner` (6), `dioe_archive` and `range_archive` (5 each), `store`, `range_store`, `date_range`, `blind/handoff_html` |
| acquisition → interpretation | 67 | `scout_organizer` (11), `events/act_snapshots_evidence` (7), `authorization_leads` (4) |
| interpretation → product | 33 | `catalog/edition_full_allocation` (11), `act_delivery` and `lifecycle_wire` (3 each) |
| registry → interpretation | 17 | `scout_organizer` (6), `events` stores (3) |
| acquisition → product | 16 | `catalog/legacy_edition_store` (3) and other `catalog` modules |
| acquisition → extraction | 12 | `native/adapter` (6), `extraction` engine (3) |
| registry → ops | 2 | unchanged from 3.1 |
| extraction → interpretation | 1 | |

Three findings:
1. **The plan's layer order puts registry below the transport it uses.** Source discovery fetches pages through `range_http`, checkpoints with `store` and `range_store`, and reuses archive readers to qualify a route. The plan puts registry (layer 1) below acquisition (layer 2), so every discovery module that fetches is a violation. Phase 4 has to choose: move the generic bounded transport and checkpoints (`range_http`'s core, `store`, `range_store`, `runner`) into a foundation package, or let route qualification call readers through an interface registry owns. Moving the transport is the smaller change; it would remove most of the 83 entries.
2. **`scout_organizer` is used as an HTML helper library.** 20 production modules import it, and 17 of them sit in a lower layer (mostly platform readers such as `range_ciga` and `range_local_diary`). 16 of those 17 take only private helpers (`_text`, `_links`, `_parse_referral_html`, `_ReferralHTML`, `_host`). Only `deepseek_scout` uses its concurso logic (`referrals`, `edital_corroborates`). Moving the helpers to a lower layer (such as `blind/handoff_html` or `core`) would remove 16 entries.
3. **`catalog/edition_full_allocation` is imported 11 times by interpretation modules.** 3.3 will decide whether it is itself interpretation, which would remove those entries.

**Modules with no importer and no host reference** (not changed; recorded for a later retirement check): `ciga_open_data_binary`, `ciga_open_data_capture`, `ciga_parent_projection`, `dossier_counterparts`, `sinj_parent_opening`. Each has a test module.

## Step 3.3: how `catalog` modules were placed

The boundary is between deriving concurso facts and publishing them. The rules that derive a fact from evidence, and the iaia tables that record it, are `interpretation`. Publishing a fact is `product`: the outbox, the `*_delivery` modules, the wire codecs, the receivers, the previews, consultation and the API.

- **interpretation (38):** recognizers and policies (`contest_opening`, `offering_policy`, `edition_authorization_link`, `edition_full_allocation`, `organizer_referral`, `workplace_*`, `replacement_row_policy`) and the iaia tables of their results (`contest_identity_store`, `act_identity_store`, `offering_store`, `opening_act_store`, `legacy_edition_store`, `replacement_row_store`, `reviewed_allocation_store`). `sinj_followup_delivery` is here despite its name: it resolves follow-up notices against signed openings. The plan's five 3.1 placements stay, including `role_matching`, which also defines the `ReviewedFact` type that `offering_store` and `listings/range_prior_edital` use.
- **registry (3):** `handoff_issuer_policy`, `handoff_canonical_issuer` and `handoff_opening_authority`, which bind a handoff proof to a verified institution or issuer.
- **core (1):** `database`, which only opens the configured PostgreSQL connection.
- **ops (9):** the five operator `*_cli` commands, `images`, `build`, and the `replay` and `withdrawal` drills (run from `replay_drill.sh` and `withdrawal_drill.sh`).
- **product (51, unchanged):** among them the live workers `act_intake`, `daily_opening` and `daily_updates`. They publish, so they sit at the top of the layers they call.

## What the allow-list holds after 3.3

234 pairs (3.2 had 231): 20 disappeared and 23 appeared.

| From → to | Pairs |
|---|---|
| registry → acquisition | 93 |
| acquisition → interpretation | 74 |
| interpretation → product | 22 |
| registry → interpretation | 19 |
| acquisition → extraction | 12 |
| acquisition → product | 9 |
| registry → extraction | 2 |
| registry → ops | 2 |
| extraction → interpretation | 1 |

Finding: **recognition and publishing are coupled.** 6 interpretation modules call `catalog/act_delivery.publish_act` directly: `edition_authorization_link`, `organizer_update`, `sinj_followup_delivery` and three `listings` modules. Others import wire codecs or `reviewed_reference_scope`. A recognizer that publishes cannot be replayed without publishing. Phase 6 should make interpretation return records and let a product module publish them.

`catalog/edition_full_allocation`, flagged in 3.2, is now interpretation, so its 11 entries are gone. The handoff registry modules add 10 registry → acquisition entries, for the same reason as finding 1 of 3.2.

With 3.3, every module has a layer chosen for it and the allow-list is the only exception list. That is the phase-3 "done when" condition.

## Decision: move files when each module is rewritten, not in phase 3

The plan says to move kept modules into `registry/`, `acquisition/` and the other layer folders, with no behavior change. After 3.1 the layer is already recorded and enforced without moving files, so a move would add only a folder that matches the map. It would cost:
- **Host commands.** Every move of a live entrypoint changes its module name in compose files and host commands (for example `rebuild.listings.daily`, `rebuild.inventory.pncp_contract_batch`). The phase-2 deploy table is not deployed yet, so moves would stack more changes on the same redeploy.
- **GPT's uncommitted drafts.** `listings/daily_dou_page_scope.py`, `supplemental_archive.py` and two of their tests have uncommitted edits. Moving `listings` would mean moving files that are being edited.
- **Repeated work.** Phases 4–6 rewrite most of `listings`, `catalog/act_intake` and the competing rule copies. A module moved now would often be moved or split again then.

Recommendation: keep the map as the source of truth in phase 3, and move each module into its layer folder when phases 4–6 rewrite it. Strongest alternative: move whole clean packages now (for example `geography` and `institutions` into `registry/`). Not recommended, because their live launchers would change before the phase-2 redeploy, for a folder name only.

**Decision (2026-11-28):** files stay where they are in phase 3. `layers.py` is the record of each module's layer. A module moves into its layer folder in the phase that rewrites it, and that move updates `layers.py`, the allow-list and any host command naming the module.
