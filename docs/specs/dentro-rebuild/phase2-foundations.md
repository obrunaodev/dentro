# Refactor phase 2 — foundations, step by step

**Status:** step 2.1 committed 2026-11-27 as `4b6975ed` (not deployed). Its full-suite run matched the phase-1 run module for module (269 passed, 39 failed, 308 modules), and the catalog compare reported 80 concursos with 0 missing, added or changed. Step 2.2 committed as `d6c174bc` (not deployed). Its full-suite run matched 2.1 except `catalog.test_sql`, which hit an import of the moved `_commit_attempt`. After that import was fixed, the module was re-run alone and its result matched 2.1 again. The catalog compare reported 80/0/0/0. Step 2.3 committed 2026-11-28 (not deployed). Its full-suite run matched 2.2 module for module, with three explained differences. `catalog.test_sql` is back to its 2.1 result. `listings.test_scout_banca_intake` passed because the run was outside 21:00–24:00 São Paulo time. `tools.test_build_national_coverage` failed until the runner put `tools/` first on its path again, and passed when re-run alone. The catalog compare reported 80/0/0/0. Step 2.4 committed 2026-11-28 (not deployed). Its full-suite run matched 2.3 except two modules. The new `catalog.test_images` passed. `tools.test_build_national_coverage` passed now that the runner puts `tools/` first on its path again. Step 2.5 (the storage client rename) committed 2026-11-28 (not deployed). Its full-suite run first showed two regressions, `storage.test_interrupt` and `accounts.test_upload_retry`; both were fixed, and each re-run alone matched 2.4. The `/fixture/v1` route rename was moved to the F4 private-upload design (decided 2026-11-28), so phase 2 is complete. This breaks the phase-2 bullets of the [refactor plan](refactor-plan.md) into commits that can each be verified on their own.

## Correction to the plan

The plan said five modules "redefine `canonical`/`digest` and should use one copy". Only some of them are real copies:

| Module | `canonical` output | Same bytes as `institutions/source`? |
|---|---|---|
| `institutions/source`, `geography/source` | sorted keys, compact, Unicode kept, NaN rejected | yes (the same function) |
| `catalog/wire` | sorted keys, compact, **ASCII-escaped**; its `digest` hashes that JSON, not raw bytes | **no**: `"São"` becomes `"São"` |
| `storage/backup` | ASCII-escaped, NaN allowed | no |
| `publishers/publisher` | Unicode kept, NaN allowed | same bytes for finite values |

`catalog/wire` is the signed host-to-host format ("Dentro canonical JSON v1"). Its digests are stored in both databases and are covered by signatures, so merging it with the Unicode form would break every existing signature and stored digest. It stays a separate function and moves with the rest of the wire code in step 2.2. `storage/backup` and `publishers/publisher` are operator tools; they keep their own copies until they move to `ops/` in phase 3.

Some functions share a name but have different limits, so they are not copies either. `decode` reads JSON up to 24 MiB in `institutions/source`; in `geography/source` the limit is the snapshot size. These stay where they are.

The plan also listed six modules for `delivery`. Only parts of two of them are generic:

- **`catalog/wire`** holds both the generic contract grammar (moved) and the private-data v1 protocol built on it: `SCHEMAS`, `ENVELOPE`, `ACK`, `validate_envelope` and `authorize`. Those schemas name contests and owners, so the protocol stays in `catalog` and imports the grammar.
- **`catalog/receiver`** holds the generic ordered commit (moved) and `apply_revision`, which writes the catalog projection (stays).
- **These stay where they are:**
  - `catalog/auth`, because it validates official-catalog envelopes;
  - `catalog/delivery_outbox`, a registry of six catalog wire formats;
  - `accounts/private_transport` and `accounts/private_delivery`, which use `accounts` internals.

  Moving any of them would make `delivery` import a higher layer.
- **The accounts ↔ catalog import cycle remains.** `accounts` still imports the v1 protocol and the outbox from `catalog`. Both packages become `product` in phase 3, where imports within one layer are allowed, so the cycle is no longer a layer violation. Splitting the v1 protocol by owner would be a change to the protocol, not a move.

Before this step, `wire.py` could be loaded twice in one process, as `wire` (flat) and as `rebuild.catalog.wire`. If that happened there were two different `ContractError` classes, and an `except` written for one would not catch the other. Whether any live process loaded it both ways was not checked. Both names now refer to the one class in `rebuild.delivery.contract`.

## Steps

| Step | Change | Size | Verified by |
|---|---|---|---|
| **2.1 core** | `rebuild/core/{encoding,urls,text}.py` hold the single copies of `canonical`, `digest`, `source_url`, `canonical_url`, `normalized`, `dates`, moved unchanged. 456 importers point at `rebuild.core`; the old modules import the names from core | 4 new files, ~470 files edited (import lines only) | full suite, catalog image build plus `import api` in it, catalog compare |
| **2.2 delivery** | `rebuild/delivery/contract.py` holds the contract grammar from `catalog/wire`: the type rules, `ContractError`, ASCII `canonical`/`digest`, `check` and `load_wire`. `rebuild/delivery/ordered_inbox.py` holds `commit_in_order` with its lane and inbox tables from `catalog/receiver`. 79 importers point at `rebuild.delivery`. The 80 attribute uses such as `wire.check(...)` in 12 files still work through `wire` and move in 2.3 | 2 new files, 79 importers | as 2.1, plus a check in the built image that `wire.ContractError is contract.ContractError` |
| **2.3 one import style** | Every local import under `rebuild/` is an absolute package import (`from rebuild.catalog.wire import ...`). That replaces 849 flat or relative imports in 252 files, collapses the 14 `if __package__:` fallbacks in `catalog` and `institutions`, and removes 22 `sys.path` edits in 21 files. `PYTHONPATH` is the repository root only in the test runner and `automation/compose.yaml`. The catalog image keeps its code at `/opt/catalog/rebuild/catalog/`, and its entrypoints become package names. Attribute uses such as `wire.check(...)` are unchanged: `wire` is now bound by `from rebuild.catalog import wire` | 265 Python files (most change only import lines), 6 runtime files (3 compose files, the Dockerfile, 2 drill scripts), 8 docs, plus the uncommitted test runner | as 2.2, plus: the image has no top-level `.py` and loads no flat module names; the host launchers' container commands import their modules |
| **2.4 one image per catalog host** | `rebuild/catalog/images.py` derives each image's file list from its entrypoints. The list is every `rebuild` module they can import, including imports inside functions, plus the files those modules open beside themselves (`pilot.json`, `careers.json`, `synthetic.json`, `fixture.txt`). From that list it renders the Dockerfile and its `.dockerignore`. `Dockerfile` (VPS) is built from `rebuild.catalog.api`: 78 files. `iaia.Dockerfile` is built from the publisher, the private iaia API and the archive services: 74 files. `test_images` fails when either file drifts from the entrypoints. The local `compose.yaml` builds the publisher from the iaia image | 1 generator, 1 test, 2 generated Dockerfiles with their `.dockerignore` files, compose and doc edits | both images build; every entrypoint imports in its image; neither image contains a `test_*` or `verify_*` file; a BuildKit probe receives exactly the listed files; the pre-phase-2 image and the new VPS image, booted on one migrated database, give identical responses on all 35 API routes |
| **2.5 storage client rename** | `rebuild/storage/sigv4.py` holds the S3 Signature Version 4 code (`HOST`, `signature`, `signature_for_digest` and the bounded `request` helper), moved unchanged from `storage/verify.py`. Production code (`evidence/storage`, `accounts/upload_quarantine`) and the `accounts`/`evidence` tests import it from there. `storage/verify.py` is again only the storage verification script; it imports the moved names by bare name, because it runs flat in its container. `storage/backup.py` now copies `sigv4.py` with the other storage files. `storage/test_interrupt` patches `HOST` on both modules, because its fake server must receive the requests made through `request` | 1 new file, 11 edited, 4 regenerated image files | the old and new functions return identical headers for the same inputs; both images rebuilt (they now carry `sigv4.py` and no longer `verify.py` or `fixture.txt`); full suite |
| 2.5b `/fixture/v1` routes | **Moved out of phase 2** (decided 2026-11-28). The paths, audiences and keys are designed together with the F4 private-upload feature; see below | | |

**Not converted in 2.3:**
- `rebuild/storage`, because its scripts run flat inside their own containers with the folder mounted at `/work`. The test runner still puts the test's own folder first on the path for `storage` and `tools` tests only.
- `tools/`, which moves to `ops/` in phase 3. Its GPU scripts are run by path on the shared GPU host.
- Two `sys.path` edits that are inside strings. They build the bootstrap code for isolated helper subprocesses in `native/images.py` and `native/layout.py`.

Each step is one commit. GPT's uncommitted drafts (`listings/daily_dou_page_scope`, `listings/supplemental_archive` and their tests) are never edited. They keep working because the original modules still import the moved names.

## What 2.1 does not change

- Nothing about how a function behaves. The function bodies are byte-for-byte the originals. The only difference is the error message for non-bytes input to `digest` in `geography/source`: it is now `Bytes required` instead of `Digest input must be bytes`, and no test or caller checks that message.
- iaia and the VPS: they run their own copies until a redeploy. That redeploy also needs `rebuild/core/` (the catalog image `COPY` list now includes it).

## The `/fixture/v1` routes are a protocol, not a name

The plan called them misnamed production routes. Reading them shows more than a name:
- **The path is part of the signed contract.** Each message carries `path` as a fixed enum value, and replies are signed over it (`ingest_authority`, `private_ingest_receiver`, `stage_attestation`, `upload_capability`). A host running the old code rejects a new path. Renaming them takes three deploys of both hosts: accept both paths, then send the new one, then drop the old one.
- **The audiences say `fixture` too**, for example `iaia-upload-fixture`. They are signed as well.
- **The code describes itself as a candidate.** Its docstrings say "synthetic upload preflight" and "loopback VPS fixture port".
- **Nothing runs it on iaia.** The 2026-11-27 iaia inventory has no `private_iaia_api` service and no `ENABLE_PRIVATE_UPLOADS`. On the VPS API these routes return 404 unless that flag is set. The VPS environment was not inventoried.

**Decision (2026-11-28):** the rename is part of the F4 private-upload design, not phase 2. If F4 ships, its production protocol (paths, audiences, keys) is designed once, and the rename is part of that. If F4 is dropped, these routes go on a removal list.

## What 2.4 does and does not cover

- **Image size.** The catalog image had 244 files in 2.3, 82 of them test files, plus the `verify_*` browser scripts. The VPS image now has 78. `private_iaia_api`, `official_archive_services` and `accounts/private_worker` are only in the iaia image. `catalog/publisher.py` (and `synthetic.json`, which it reads) is still in the VPS image, because `accounts/scope_feed.py` imports its `NoRedirect` redirect handler. Moving that class is a code change, left for phase 3.
- **The iaia worker image is not built from this repository.** `automation/compose.yaml` runs workers from `DENTRO_AUTOMATION_IMAGE`, a runtime image set on the host, with the release checkout mounted at `/opt/dentro`. Writing a Dockerfile for it would mean reproducing that host image (Poppler, Tesseract, Docling, RapidOCR) without a way to check it against the running one. That step needs the host's image inventory first, so 2.4 covers only the two catalog images.
- **Not exercised:** the private-upload path of the VPS API (`ENABLE_PRIVATE_UPLOADS`), and the iaia services beyond importing them. Starting them needs transfer keys, TLS files and object storage.
- **Commands that ran test code inside a catalog container** (the `test_sql` commands in `catalog/README.md`) now mount the checkout, because the images no longer contain tests.

## Correction: what the catalog compare measures

`localhost:18129` is an SSH tunnel to the preview running on iaia, not a local stack. The catalog compare reported after 2.1, 2.2 and 2.3 therefore shows only that the iaia preview's data did not change. It did not run any code from these commits. It becomes a check of this refactor only after that preview is redeployed from the new code. The route-by-route boot comparison in 2.4 is the local check that ran this code.

## What 2.3 changes for a deploy

Nothing changes on iaia or the VPS until a redeploy. When the redeploy happens, the commands that each host defines outside this repository change along with the image:

| Old command | New command |
|---|---|
| `uvicorn api:app` (image default) | `uvicorn rebuild.catalog.api:app` (new image default) |
| `python publisher.py send` | `python -m rebuild.catalog.publisher send`, from the iaia image (2.4; also its default command) |
| `uvicorn official_archive_services:iaia` / `:browser` | `uvicorn rebuild.catalog.official_archive_services:iaia` / `:browser`, from the iaia image (2.4) |
| `uvicorn private_iaia_api:app` | `uvicorn rebuild.catalog.private_iaia_api:app`, from the iaia image (2.4) |
| worker `PYTHONPATH=/opt/dentro/rebuild/catalog:/opt/dentro/rebuild/institutions:/opt/dentro` | `PYTHONPATH=/opt/dentro` |

The in-repo compose files and drill scripts already use the new forms. A file run by its path (`python3 rebuild/x/y.py`) now needs the repository root on `PYTHONPATH`. The documented commands for the affected files therefore use `python3 -m rebuild.x.y` from the repository root.

## Defect introduced in 2.1, fixed in 2.3

`institutions/run.py`, `institutions/directories.py` and `geography/run.py` start a container that mounts only their own folder and runs a file there by name. After 2.1 those folders import `rebuild.core`, so those commands failed with `No module named 'rebuild'`. The breakage was reproduced in the launcher image: `sync.py --help` works on the files before 2.1 and fails on `d6c174bc`. No test covers these launchers, and none of them is a running service. 2.3 mounts the repository root at `/workspace` and runs the module with `-m`. In the same image, every module these launchers start now imports. The host-side capture call in the same launchers also uses `-m` now.

## Defects found on the way (not fixed here)

- `catalog/Dockerfile` copies `events/reviewed_notice_proof.py`, but `Dockerfile.dockerignore` does not allow that file. A BuildKit build (the default builder) would fail with "not found"; the legacy builder ignores that file and succeeds. Fixed in 2.4: the `.dockerignore` is now generated from the same list as the `COPY` lines, and `test_images` checks both.
- On this Mac, BuildKit cannot see the local `dentro-runtime:local` image and tries to pull it. Local builds currently need `DOCKER_BUILDKIT=0`.
- `infra/run_suite.py` fails inside a git worktree because it reads `.git/HEAD` directly.
