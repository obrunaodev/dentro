# Refactor phase 1 — removal list

**Status:** done, 2026-11-27, in commits `16c6b41e`, `0aabdddf`, `a62f6617`, `3d0f0d6a` and `db8da4e3`.
One dependency surfaced during removal: `catalog/build.py` loaded `rebuild/app/build.py` for the
reviewed runtime image digest, so that constant moved into `catalog/build.py` (commit `0aabdddf`).
Verification: the full suite ran 308 modules (324 minus the 16 removed test modules). Every remaining
module had the same outcome as the baseline except `listings.test_scout_banca_intake`. That module
fails the same way on the untouched `HEAD` when run between 21:00 and 24:00 São Paulo time, because
its dates use UTC while the code uses the São Paulo date. The catalog compare reported 80 concursos,
0 missing, 0 added and 0 changed.

This narrows the "Retire" list of the [refactor plan](refactor-plan.md) to files that pass every check below.

## How each file was checked

A file is on this list only if all of these hold:

1. **An audit flagged it** as unused, broken or a one-off, in the five-part audit of `rebuild/` and `tools/`.
2. **Nothing live reaches it.** Its module can't be reached by following imports from anything that runs today:
   - the 20 modules the running iaia containers and cron jobs execute (from the 2026-11-27 inventory);
   - the VPS `api`, the catalog `publisher`, the archive services and the private iaia API;
   - the source-recheck advice worker.

   Imports were matched generously: bare names, code embedded in strings and `python -m` calls all count, so any doubt keeps a file.
3. **It isn't patched into a running container.** No running container on iaia bind-mounts it.
4. **No live module or its test imports it.** Where a candidate is used by a test of live code, it stays. That excluded `reviewed_allocation(_store)`, `recheck_ciga_openings`, `ciga_open_data_binary`, `ciga_open_data_capture`, `ciga_parent_projection` and `dossier_counterparts`.
5. **It is not an operator tool still worth keeping.** That excluded `migrate.py`, `infra/manage.py`, the repair CLIs, `storage/backup.py` and the blind-week replay used by the evaluation docs. Operator tools move to `ops/` in phase 3, not now.

The check also corrected the earlier plan: `rebuild.listings.national_demand` and `tools.seed_sp_doe_publishers` run from iaia's crontab, so both stay.

## Commits

Each group is one commit, touching only these paths. GPT's uncommitted drafts are not included.

| # | Commit | Files | Why |
|---|---|---|---|
| 1 | `chore: remove broken and unused listing seeds` | `listings/source_registry_seed.py`, `listings/mg_municipal_archive_profiles.py`, `listings/municipal_diary_profiles.json` | The first file does not parse (line 37). The other two are referenced nowhere |
| 2 | `chore: retire the superseded B1.2 app shell` | `rebuild/app/` (17 files) | It serves only `/api/health`; the live UI is `rebuild/catalog/web` |
| 3 | `chore: remove unused catalog policies and CLIs` | `catalog/` `lifecycle`, `printed_registration`, `official_native_freshness`, `municipal_finality_recheck`, `organizer_finality`, `sinj_signed_intake`, `sei_signed_opening`, `reviewed_parent_batch`, `reviewed_organizer_opening`, `reviewed_mirror_opening`, `municipal_history_delivery`, `workplace_backfill`, plus each one's own test | The live lifecycle is `events/act_snapshots_evidence`. The rest are one-investigation CLIs or policies with no caller |
| 4 | `chore: remove unused listing interpreters` | `listings/` `collective_choice_annex`, `collective_workplaces`, `dossier_workplace_units`, `municipal_parent_links`, plus their tests | No production caller. `municipal_parent_links` served only `municipal_history_delivery` (commit 3) |
| 5 | `chore: drop the native PostgreSQL fallback` | `infra/verify_native.py` and its README section | Its own docstring says it does not satisfy the gate |

In total that is 35 files (3,756 lines) plus `rebuild/app/` (about 480 lines).

## Acceptance

Before committing each group:
- Re-run the import check: no remaining reference outside the removed files.
- Run `python3 rebuild/infra/run_suite.py`. The passing count may only fall by the removed modules' own tests, and no module that passed before may fail.

After all groups:
- `tools/catalog_snapshot.py --compare` must still report 0 missing or changed concursos.

This repository change does not touch iaia: its services run from their own directories, not from this checkout.

## Not in phase 1

- **VPS image slimming** (stop copying tests and browser scripts): a separate change, verified by building the image.
- **The two orphan tables:** a schema change, which belongs to the phase 8 baseline.
- **Legacy `backend/` tools:** they retire with `backend/`.
- **Moving verification scripts and operator CLIs to `ops/`:** phase 3.
