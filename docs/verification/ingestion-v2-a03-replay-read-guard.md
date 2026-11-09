# Gazette replay read guard

9 November 2026. Local-only guard on replay event schema from `59c9743`; no live deployment. A replay can invalidate already-published act evidence before every affected workspace is reprojected, so pending events suppress only affected workspace IDs from active, followed, history and discovery lists. Detail, documents, profile eligibility and workspace/opportunity chat return a clear HTTP 409 while those IDs are affected. The existing catalog pending notice is shown across all catalog views and states that items may be temporarily hidden. Unrelated workspaces remain accessible. The guard is repeated after long-running official-document/chat work to detect new events before returning a response.

Affected identities are derived immediately from the event's source/resource and versioned discovery links or resource grants, not from the asynchronous replay scan. Alias chains are resolved in bounded batches, including merged workspace aliases. PostgreSQL takes the same admission-pool advisory lock in shared mode before the catalog state share lock so merges cannot move ownership between root resolution and the query; replay start takes the catalog row exclusively. SQLite uses a read transaction. Completed events remain guarded until the public snapshot's published revision reaches the event's required revision; this prevents old snapshot items from reappearing after the replay barrier clears but before new publication.

Prepared runtime command with isolated PostgreSQL and `DENTRO_DOWNLOAD_RESERVE_BYTES=0` in tests:

```text
python -m unittest test_ingestion_replay_guard test_catalog_views_api -q
Ran 16 tests in 18.884s

OK
```

This covers old-version identity, unrelated workspaces, workspace alias merge, pre-scan event, post-completion/pre-snapshot guard, public catalog/detail/documents/chat/profile, followed view, and deterministic PostgreSQL serialization of replay start and alias merge. It is not a real browser interaction or a load benchmark. The held shared admission-pool lock and affected-workspace query must be measured on a production-shaped copy; all frontend/API routes and any CDN caching require integrated release validation. A temporary PostgreSQL instance was isolated from existing services. No GPU used.

Frontend command `NODE_PATH=/Users/bruno/projects/dentro/frontend/node_modules node --test test/ingestion-coverage.test.cjs`:

```text
# tests 10
# pass 10
# fail 0
# skipped 0
```

TypeScript `tsc --noEmit` exited 0 using the existing local dependencies. Strongest alternative: block every catalog request while any replay runs. Rejected because it would unnecessarily deny unrelated concursos; this guard limits suppression to records with actual source/resource evidence dependencies.

Follow-up: catalog list and individual detail now hold a guarded read interval across snapshot/catalog record loading and replay checks, rather than checking after reading an old file on a separate connection. Deterministic PostgreSQL publisher-race test locks the snapshot interval and confirms a publisher cannot advance `published_revision` until the old view has been filtered. The updated SQLite/PostgreSQL combined command returned:

```text
Ran 17 tests in 25.291s

OK
```

An initial repeat was attempted after the disposable PostgreSQL container had already been stopped and failed with seven hostname-resolution errors; recreating the isolated container produced the passing result above. Chat does not hold the catalog read lock throughout model inference: it rechecks replay status and workspace evidence before returning. Full browser/CDN and large-catalog lock-duration validation remain required before deployment.

During long-running chat inference, the captured published catalog facts are now compared with the current catalog record under the replay read lock before returning; a changed record produces HTTP 409. The actual chat regression changes the stored salary during the model call and verifies rejection, on both SQLite and isolated PostgreSQL:

```text
Ran 2 tests in 8.050s

OK
```
