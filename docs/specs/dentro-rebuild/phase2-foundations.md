# Refactor phase 2 — foundations, step by step

**Status:** step 2.1 implemented 2026-11-27 (not yet deployed). Steps 2.2–2.5 are proposed. This breaks the phase-2 bullets of the [refactor plan](refactor-plan.md) into commits that can each be verified on their own.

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

## Steps

| Step | Change | Size | Verified by |
|---|---|---|---|
| **2.1 core** | `rebuild/core/{encoding,urls,text}.py` hold the single copies of `canonical`, `digest`, `source_url`, `canonical_url`, `normalized`, `dates`, moved unchanged. 456 importers point at `rebuild.core`; the old modules import the names from core | 4 new files, ~470 files edited (import lines only) | full suite, catalog image build plus `import api` in it, catalog compare |
| 2.2 delivery | Move `catalog/{wire,auth,receiver,delivery_outbox}` and `accounts/{private_transport,private_delivery}` into `rebuild/delivery`. This removes the accounts → catalog imports (2 accounts files import catalog; 14 catalog files import accounts) | ~10 moved files, importers rewritten | as 2.1, plus the signed-lane tests unchanged |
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
