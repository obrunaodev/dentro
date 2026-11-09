# M02 — destination proof preview

9 November 2026. Started 18:29:19 America/Sao_Paulo against clean integrated `37c8457`; deadline 19:14:19. Status: **incomplete**. Commit `5efaa90` adds a non-authorizing preview, not a queue migration or deployment.

`assess_destination` takes preliminary M01 output and verifies the two stored legacy job rows and matching payload, a real origin and its source observation, that exact observation's current discovery record and workspace link, confirmed institution and edital plus current issuer evidence, an exact source/record/resource/unit grant, and a canonical association with an existing runnable queued reconciliation or persisted applied generation. It requires the current v2 epochs to match for a `destination_evidenced` result. Changed/removed representative, mismatched source/resource, stale record or authority, wrong institution/edition, absent independent grant, ambiguous destination, exhausted or stale job all defer. It does not create destinations or mutate jobs, facts, associations or provenance.

The preview optionally supports `allow_paused=True`: if shared processing and catalog publication are paused and the source route is still v2, it can identify existing evidence and return `destination_requires_rebinding`; this is **not** proof that the stale queued v2 job can run. Its proposed provenance includes the old origin, source and observation; it is returned only, not stored. A real M01 frozen-manifest -> legacy-to-paused transition -> M02 preview fixture verifies this path and keeps both jobs queued. All outcomes have `retirement_authorized: false`.

M02 remains incomplete because no code yet creates a missing canonical destination or atomically attaches the proposed origin evidence to `resource_provenance`. M01's paused shared route prevents ordinary v2 `request_association` from capturing ownership. Resuming v2 changes its epoch, so stale v2 queue jobs need a fenced, transactional rebind before they can run. The smallest safe continuation is to design a coordinator-owned migration transaction that locks current paused route epochs and the source, workspace, resource, association, then job rows in the documented order; revalidate the frozen selection and current grant/identity, atomically record the original provenance edge and prepare/rebind exactly one destination under the eventual new epoch, and prove crash/restart and route-change races on PostgreSQL. Do not change epochs, cancel an old job, or call the preview as authority until that contract is implemented and tested (M03).

The preview receives an M01 assessment as input and rechecks candidate rows, but does not itself authenticate that M01 was called or reread the SQLite manifest. It reads a changing database in a normal transaction without the complete cutover lock set. Therefore neither result is a durable migration decision; M03 must reread the frozen manifest and lock/revalidate every current dependency before committing. It also deliberately defers multiple competing grants, cross-kind duplicate pairs, unresolved identities, source ownership transitions and non-ready pending destinations rather than guessing.

Prepared-runtime isolated PostgreSQL and SQLite command:

```text
docker run --rm --network dentro-ingestion-v2-test -v /private/tmp/dentro-completion-migration:/work -w /work -e PYTHONPATH=backend:backend/tests -e DENTRO_TEST_DATABASE_URL=postgresql://postgres@dentro-m02-test-pg/dentro_test dentro-ingestion-v2:test timeout 90 python -m unittest test_ingestion_migration_destination test_ingestion_migration_assessment test_ingestion_queue_manifest -q
Ran 48 tests in 22.679s

OK
```

Tests use synthetic but real admission, issuer, source, document, association and database paths. They cover repeated read-only assessment, independently linked origins, retained work after one grant is revoked, one association/reconciliation for two origins, wrong institution/edition, missing or revoked grants, paused/stale route, exhausted work, changed representative, applied generation, and real frozen manifest input. They do not prove live migration or automatic extraction across all cases. An initial host-Python attempt failed because `pypdf` is missing; rerunning in the prepared image resolved that environment problem. An intermediate test incorrectly nested database connections during a write and was stopped/corrected; the recorded final suite passed. Temporary PostgreSQL was stopped; no live database, GPU, services or other drafts changed.

Strongest alternative: treat a matching existing file URL or publisher as enough to retire a duplicate. Rejected because neither establishes the correct edition, current authorization or a runnable surviving task.

## Continuation — active v2 mapping

Continuation started at 18:45:59 and finished at 18:57:01, before the original 19:14:19 deadline. The earlier `incomplete` status describes the preview at that point; the remaining M02 active-v2 mapping behavior is now implemented. This is not M03 retirement, a production migration or deployment.

`ingestion_migration_materialize.retain_destination` runs only when the affected source and shared-resource routes are currently owned by v2. It checks both unchanged legacy rows, exact origin, current source record, grant, canonical confirmed institution/edition, issuer authority and immutable resource version. It creates a missing `contest_resources` association through the existing `request_association` path, or reuses a valid queued/applied association, and records the legacy origin as a deterministic `resource_provenance` edge in the same PostgreSQL transaction. It locks and rechecks the legacy pair and origin after registration; a changed pair rolls back the new association, job and provenance. It never cancels either legacy row or authorizes retirement. Results on paused/stale routes, changed/ambiguous evidence, exhausted or unowned work, or absent immutable bytes defer. A paused destination proposal still needs later ownership rebinding; this is not done automatically. Existing suppressed, waiting, failed and stale associations are not revived.

Actual M01 frozen-manifest input was tested through legacy-to-paused shared ownership and subsequent v2 activation: mapping deferred while paused, created one v2 association after activation, stored one origin edge and left the old queue row queued. Two equivalent origins map to one task; revoking one grant does not erase the independently current grant. Actual source authority revocation prevents its own mapping. PostgreSQL concurrent same-origin submissions coalesce to one destination/edge; a contender seeing changed state can defer and succeeds on reassessment. A database trigger changed the legacy candidate after provenance insertion to prove the full transaction rolls back. Actual CPU extraction reuse is tested separately in B02; M02 does not run extraction or a live crawl.

The final prepared-runtime command used the same isolated test database and image, with:

```text
python -m unittest test_ingestion_migration_destination test_ingestion_migration_assessment test_ingestion_queue_manifest -q
Ran 66 tests in 35.936s

OK
```

The isolated PostgreSQL container was stopped. No real queues, application services, GPU services or unrelated drafts changed. A stale route retry/concurrency check and authority revocation test passed on PostgreSQL; exhaustive global lock-order safety and performance at production cardinality still require C14. The two-source behavior tested here uses two independently granted records from one publisher; a real two-publisher revocation integration case is not established by this suite. Missing raw bytes or an already-stale canonical destination are safely deferred rather than fabricated or automatically rebound. The preview and materializer do not authenticate the caller-supplied M01 assessment against the frozen SQLite manifest: M03 must reread that manifest and revalidate under cutover locks before retiring any job.

Strongest alternative: create/update a destination while shared processing is paused. Rejected because existing v2 scheduling requires a current owner epoch; writing a job with the old receipt would create work that cannot safely execute.
