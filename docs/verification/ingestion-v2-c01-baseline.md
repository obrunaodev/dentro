# C01 — clean release and deployment baseline

Captured 2026-11-06 16:26 UTC. Starting commit `73e261d5f9b9e1adc1e45ea5d64e360e2fdec92c`. This receipt and the manifest are documentation only. No application changes, migration, deployment, job changes, service restarts or GPU work were performed.

## Clean release input

[Committed-tree manifest](ingestion-v2-c01-release-manifest.txt) is the output of `git ls-tree -r --full-tree 73e261d5f9b9e1adc1e45ea5d64e360e2fdec92c`. It has 687 entries and SHA-256 `25972897cf1338600bf2d7edce9722fd890019205e3d92b6df335f8050d4cd22`. Each line identifies a committed Git blob and path; it is a source manifest, not a built image or a deployment approval. Recreate a clean source tree from that commit, not the working directory. This receipt's own commit is documentation-only and is not part of the manifest.

All pre-existing drafts are excluded, not classified as prerequisites:

- Modified: `backend/app/dispatcher.py`, `ingestion_facts.py`, `ingestion_hierarchy_invalidation.py`, `ingestion_schema.py`, `main.py`.
- Untracked: `backend/app/ingestion_linked_act_policy.py`, `ingestion_native_cache.py`, `ingestion_native_cache_inputs.py`, `ingestion_projection_event_phase.py`, `ingestion_projection_frameworks.py`, `ingestion_projection_reduction_schema.py`, `ingestion_projection_values.py`.
- Untracked tests: `backend/tests/test_ingestion_native_cache.py`, `test_ingestion_projection_event_phase.py`, `test_ingestion_projection_outbox.py`, `test_ingestion_projection_values.py`.

The existing handoff describes these as unfinished work. Their exclusion is a release isolation decision, not proof they are unnecessary for every later gate. Determine any prerequisite from the relevant task and its tests; do not stage these drafts blindly.

## Live deployment snapshot

Read-only SSH and Docker inspection found `/home/iaia/dentro-current` points to `/home/iaia/dentro-releases/50f11e5-20261105T222243Z`. `dentro-api-1` was running image `sha256:45abb3f96e852ddc0ba093e607ab9d83d1856c38cf3bff15dc2e3f563a5b6920`. PostgreSQL read-only queries with a 15-second statement timeout returned maximum ingestion schema version **36** and **no configured ingestion routes**. These are live observations, not evidence that the local commit was deployed.

At the snapshot, seven unexpired queue leases were running: four `collection`, one each `contest_attach`, `document_link_attach`, and `institution_discovery`. Queued counts were 661,531 `contest_attach`, 467,376 `document_link_attach`, and 38,163 `document_links`; 54,274 `source_repair` were also queued. Counts change while workers run; they do not establish a completion time or a deadlock. Full kind/state counts were inspected but not copied as a permanent queue manifest.

Docker reported scheduler, collection, discovery, publication, CPU-layout and related Dentro workers running; model, GPU extraction and source-agent containers were stopped. This reports container state, not whether a GPU is currently in use. The API, database and browser containers were running. The database-backup container was starting when inspected; its eventual health was not checked.

Selected actual container commands:

- Scheduler: `python -m app.dispatcher`.
- Collection worker: `python -m app.worker --kind collection --concurrency 4`.
- Preparation worker: `python -m app.worker --kind extraction --concurrency 1`.
- Discovery worker: `python -m app.worker --kind discovery --concurrency 1`.
- Catalog publisher: `python -m app.worker --kind catalog-publisher --concurrency 1`.

These commands were read from container configuration; they are not instructions to restart them.

## Verification and release status

`git ls-tree -r --full-tree HEAD`, `shasum -a 256` and `wc -l` produced the manifest, hash and count above. PostgreSQL returned `schema: 36`, `routes: []`, and the lease and queue counts listed above. Docker inspection returned the release path, image and commands. No test suite was run because this task changes no application behavior. The requested local compose-file glob failed because those names were not present; actual running container configuration was inspected instead.

C01 baseline: **recorded and verified**. Application behavior: **unchanged**. Release image: **not built**. New code: **not deployed or activated**. Migration effect: **none**. End commit is the commit containing this receipt; it can be identified with `git log -- docs/verification/ingestion-v2-c01-baseline.md`.

The strongest alternative was to use the existing dirty working tree as a release snapshot. It was rejected because its unfinished schema and worker drafts would contaminate the release. C02 can proceed from the committed clean source manifest; production cutover remains blocked by the separate remediation and rehearsal gates.
