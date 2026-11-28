# Refactor phase 2 — foundations, step by step

**Status:** step 2.1 committed 2026-11-27 as `4b6975ed` (not deployed). Its full-suite run matched the phase-1 run module for module (269 passed, 39 failed, 308 modules), and the catalog compare reported 80 concursos with 0 missing, added or changed. Steps 2.2–2.5 are proposed. This breaks the phase-2 bullets of the [refactor plan](refactor-plan.md) into commits that can each be verified on their own.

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
| 2.3 one import style | Replace flat sibling imports: 187 in 53 `catalog` files, 42 in 15 `institutions` files, 9 in 4 `geography` files. Remove 24 `sys.path` edits in 9 packages. Set `PYTHONPATH` to the repository root only, in the test runner, `automation/compose.yaml` and the catalog image | about 100 files, plus 3 runtime configs | as 2.1; iaia only picks this up on redeploy, so the redeploy needs the new `PYTHONPATH` |
| 2.4 one image per host | Replace the per-file `COPY` list with a VPS image built from `product` + `delivery` + `core` only, and an iaia image for the workers. Ship no tests or browser scripts in the VPS image (finishes the phase-1 image item) | 2 Dockerfiles | build both; import every entrypoint inside each; the VPS image contains no `test_*` or `verify_*` |
| 2.5 renames | Rename `/fixture/v1/...` private-upload routes (7 references in 5 `accounts` files) and `storage/verify.py` (the production S3 client) | small | the new route and the old route both work for one deploy, then the old one is removed, because the VPS and iaia deploy separately |

Each step is one commit. GPT's uncommitted drafts (`listings/daily_dou_page_scope`, `listings/supplemental_archive` and their tests) are never edited. They keep working because the original modules still import the moved names.

## What 2.1 does not change

- Nothing about how a function behaves. The function bodies are byte-for-byte the originals. The only difference is the error message for non-bytes input to `digest` in `geography/source`: it is now `Bytes required` instead of `Digest input must be bytes`, and no test or caller checks that message.
- iaia and the VPS: they run their own copies until a redeploy. That redeploy also needs `rebuild/core/` (the catalog image `COPY` list now includes it).

## Defects found on the way (not fixed here)

- `catalog/Dockerfile` copies `events/reviewed_notice_proof.py`, but `Dockerfile.dockerignore` does not allow that file. A BuildKit build (the default builder) would fail with "not found"; the legacy builder ignores that file and succeeds. Fixed in step 2.4 when the copy list is replaced.
- On this Mac, BuildKit cannot see the local `dentro-runtime:local` image and tries to pull it. Local builds currently need `DOCKER_BUILDKIT=0`.
- `infra/run_suite.py` fails inside a git worktree because it reads `.git/HEAD` directly.
