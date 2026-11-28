# Refactor phase 3 — layer boundary, step by step

**Status:** step 3.1 implemented 2026-11-28, not committed, not deployed. This note splits the phase-3 bullets of the [refactor plan](refactor-plan.md) into steps that can each be checked on their own.

## Steps

| Step | What changes | Files | Checked by |
|---|---|---|---|
| **3.1 layer map and test** | `rebuild/infra/layers.py` gives every module under `rebuild/` and `tools/` one of eight layers. `test_layers` fails when a module imports from a higher layer and the import is not on `layer_allow.json`, and also when an allow-list entry no longer occurs. Nothing moves and no runtime code changes | 1 module, 1 test, 1 generated allow-list | `infra.test_layers` passes locally and in the suite container |
| 3.2 assign `listings` modules | Each of the 253 non-test `listings` modules gets its real layer in `MODULES`, from what it does (for example, a module that matches concurso wording becomes `interpretation`). Map only | `layers.py`, allow-list | the allow-list shrinks or changes only by the reassigned modules; each reassignment names its reason |
| 3.3 assign `catalog` modules | The same for the 111 non-test `catalog` modules | `layers.py`, allow-list | as 3.2 |
| 3.4 physical moves | **Needs a decision**; see below | | |

## How 3.1 assigns layers

The layers, lowest first: `core`, `delivery`, `registry`, `acquisition`, `extraction`, `interpretation`, `product`, `ops`. A module may import its own layer or a lower one. `ops` is last, so it may import anything, and nothing else may import it.

1. **By file name.** Every `tools/` module, every `run.py` and `verify.py` launcher, and every `test_*` and `verify_*` file is `ops`. Tests may set up databases and fixtures from any layer; production code must never import them.
2. **By override.** `MODULES` lists the modules the audit placed outside their package's layer (refactor plan, section 3). Examples: `listings/scope_policy` is `registry`; `listings/dossier_extraction_*` and `dossier_table_*` are `extraction`; `catalog/act_assembly` and `identity` are `interpretation`; `storage/sigv4` is `acquisition`, because the evidence archive and private uploads call it.
3. **By package.** `geography`, `institutions`, `publishers` and `inventory` are `registry`. `blind`, `evidence` and `listings` are `acquisition`. `extraction`, `native` and `repair` are `extraction`. `events` is `interpretation`. `catalog` and `accounts` are `product`. `infra`, `migrations`, `storage` and `automation` are `ops`.

One override from the plan was left out. The plan put `catalog/wire`, `auth`, `delivery_outbox` and `accounts/private_{transport,delivery}` in `delivery`, but step 2.2 found they hold catalog and account logic, so they stay `product`.

Today 900 modules get a layer: 390 `ops`, 268 `acquisition`, 120 `product`, 61 `extraction`, 31 `registry`, 20 `interpretation`, 7 `delivery`, 3 `core`.

## What the allow-list holds today

The allow-list holds 165 imports that point upward, counted as distinct (importer, imported module) pairs.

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

## Decision needed before 3.4: move files now, or when each module is rewritten

The plan says to move kept modules into `registry/`, `acquisition/` and the other layer folders, with no behavior change. After 3.1 the layer is already recorded and enforced without moving files, so a move would add only a folder that matches the map. It would cost:
- **Host commands.** Every move of a live entrypoint changes its module name in compose files and host commands (for example `rebuild.listings.daily`, `rebuild.inventory.pncp_contract_batch`). The phase-2 deploy table is not deployed yet, so moves would stack more changes on the same redeploy.
- **GPT's uncommitted drafts.** `listings/daily_dou_page_scope.py`, `supplemental_archive.py` and two of their tests have uncommitted edits. Moving `listings` would mean moving files that are being edited.
- **Repeated work.** Phases 4–6 rewrite most of `listings`, `catalog/act_intake` and the competing rule copies. A module moved now would often be moved or split again then.

Recommendation: keep the map as the source of truth in phase 3, and move each module into its layer folder when phases 4–6 rewrite it. Strongest alternative: move whole clean packages now (for example `geography` and `institutions` into `registry/`). Not recommended, because their live launchers would change before the phase-2 redeploy, for a folder name only.
