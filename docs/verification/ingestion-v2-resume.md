# Ingestion v2 pause checkpoint

**Historical checkpoint:** work resumed after this pause. For the current implementation, schema and remaining gates, see [ingestion-v2-progress.md](ingestion-v2-progress.md).

Paused at the user's request on 2026-11-04 because their network connection will change.

Branch: `codex/concurso-ingestion-v2`.
The preceding commit is `83aba57 feat: supervise fair bounded CPU turns`.
This checkpoint is committed with the owned-resource download and handoff implementation.

## Saved implementation

Read `docs/specs/concurso-ingestion-v2.md`, its acceptance and rollout companions, and `docs/verification/ingestion-v2-progress.md` before continuing.

R1/R2/R3 storage and policy foundations and R4 physical CPU admission/supervision primitives are committed. The current change adds byte-only downloads with current ownership checks, disk-reserve deferral, an atomic resource-materialization handoff, bounded batches of 32 grants, and coalescing to the latest raw version. Terminal/excluded workspaces retain inventory without requesting deep processing. Changed inputs immediately request projection refresh.

The additive schema is version 8. These internal functions are not wired into production worker dispatch. No new pipeline has been deployed or activated. No bare-metal, GPU, shared service or host-runtime configuration changed.

## Verified state

Latest focused command, with real disposable PostgreSQL enabled:

```text
python -m unittest test_ingestion_downloads test_ingestion_fetch test_ingestion_admission test_ingestion_contracts -v
Ran 103 tests in 36.513s
OK
```

Receipt: `/tmp/dentro-ingestion-r4-handoffs-final.log` on this Mac; this temporary file is not a durable repository artifact.

The latest broad backend regression predates R4: 1163 tests, 3 failures, 57 errors, 268 skips. Its 60 failing IDs exactly matched the reproduced baseline. A full R4 regression and the complete specification acceptance gates remain outstanding.

The strongest download alternative was to fan out one download for each discovered proof. It was rejected because independent proofs of the same resource should share bytes and produce one reconciliation generation.

## Local test environment

The existing image `dentro-ingestion-v2:test` runs bind-mounted source; it is not a newly built deployable application image. No packages were added.

The disposable container `dentro-ingestion-v2-postgres` uses `postgres:16-alpine`, network `dentro-ingestion-v2-test`, and tmpfs at `/var/lib/postgresql/data`. It has no published ports or GPU access. Stopping it clears test database contents; those schemas are intentionally disposable. Restart with:

```sh
docker start dentro-ingestion-v2-postgres
```

If the container is absent, recreate it on the existing test network:

```sh
docker run -d --name dentro-ingestion-v2-postgres \
  --network dentro-ingestion-v2-test \
  --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  -e POSTGRES_DB=dentro_test postgres:16-alpine
```

Wait for PostgreSQL readiness, then run focused tests from the repository root:

```sh
docker run --rm --network dentro-ingestion-v2-test \
  -v "$PWD:/workspace" -w /workspace \
  -e PYTHONPATH=backend:backend/tests:. \
  -e DENTRO_TEST_DATABASE_URL=postgresql://postgres@dentro-ingestion-v2-postgres/dentro_test \
  dentro-ingestion-v2:test python -m unittest \
  test_ingestion_downloads test_ingestion_fetch \
  test_ingestion_admission test_ingestion_contracts -v
```

Repeated test schemas accumulate in tmpfs; restart only this disposable container if its storage fills. Never apply that cleanup to a production database.

## Resume priorities and remaining gates

1. Check git status and this checkpoint; continue from saved commits rather than restarting implementation.
2. Build actual finite CPU consumers around the committed pool/supervisor: preview, native extraction, layout and OCR; persist page progress and fenced results before releasing each physical turn. Connect gazette indexing to this admission path.
3. Wire source enumeration, authority, bounded inspection, download/materialization, reconciliation, merge and projection handlers behind disabled ownership routes. Existing production dispatch does not yet support these new job kinds.
4. Implement fair historical frontiers and incremental link scans. Gazette acquisition must support verified edition evidence before a contest workspace exists. Ordinary contest pages still need bounded inspection to prove outgoing document ownership.
5. Connect scoped lifecycle, IT/regime/workplace evidence and authorization allocation to actual projections; retract obsolete facts promptly. Add browser/API visibility and partial-content chat behavior.
6. Complete legacy association migration, retirement journal, shadow replay, rollback rehearsal, official-source canaries, all acceptance gates, and staged activation. No completeness claim or ETA is established yet.

Known engineering gaps: HTTP socket timeouts do not establish a whole-download deadline; per-host throttling is not integrated. Shared fetches must be retargetable from revoked source evidence to independently valid evidence. HTML semantic projection and document-identity grant qualification remain incomplete. Archive-key validators currently differ in allowed prefix characters and need verification against existing valid archives. These are implementation tasks, not administrator review requests.

Preserve the intentional running/stopped state and configuration of Dentro, Cisca and BH Maps. Do not activate the partial pipeline or change shared GPU runtime configuration while resuming this work.
