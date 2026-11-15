# ST08 — Atomic generic source-run storage

**The generic writer acceptance is closed on isolated PostgreSQL. Not deployed.**
Started 2026-11-15 13:52:47 UTC; deadline 14:37:47 UTC. Baseline `0ee096f`,
initially clean, in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
No historical observation, reference, migration or other draft was rewritten.
ST09/direct-writer qualification and ST10 operation receipts are not included.

## Implementation and boundaries

- `publication_storage.prepare_source_observations` computes the existing discovery
  fingerprint and prepares lossless codec output before opening the persistence
  transaction or taking its writer locks. It carries the original record, prepared
  storage and existing enriched-evidence predicate together.
- The derived-field set and metadata-versus-evidence distinction are unchanged.
  Empty document placeholders alone coalesce. Repeated document evidence and
  explicitly cleared cursors/errors/progress continue retaining separate events.
- Both progressive and non-progressive generic branches call `store_observation`
  in the existing source-run transaction. The database-assigned observation ID
  binds typed discovery records, immutable source-document references and any
  progressive workspace/link/scan handoff. The old raw insert/bulk insert paths
  were removed. No new schema or runtime flag was introduced.
- The existing database storage-control mode remains authoritative. Default
  `inline_only` stores the complete original JSON without shared content rows;
  mixed/normalized-required modes share eligible heavy strings. Small metadata
  records stay inline. Independent sources/runs retain distinct event IDs and
  permissions even when their exact content snapshot or string literal is shared.
- Source summaries, latest-document ledger, document retry budgets, collection
  checkpoints, invalidation, inventory and outbox effects still commit with the
  same generic persistence transaction. Source summaries/jobs do not acquire a
  second copy of page text in the qualified workflows.
- Existing post-persistence materialization remains a separate, fenced workflow.
  ST08 does not claim one transaction spanning classification or network/CPU work.
  Its existing decision/source/lease checks and deferred replay behavior remain
  intact; worker/commit regressions were rerun. Operation-level post-commit retry
  coalescing is still ST10's responsibility.
- Unsupported newly submitted codec structures fail explicitly before any source
  run is written, leaving the original caller input and all existing rows intact.
  Unsupported historical-row migration/quarantine is not performed by this writer.

The non-trivial alternative was retaining a direct bulk-insert fast path for inline
mode. It was rejected because a second writer could bypass the canonical mode,
identity and policy checks. Bulk/common-store optimization belongs to later measured
performance work. No ingestion speedup is claimed by this phase. The existing
source transaction remains together rather than splitting its side effects into
independently committed helper calls.

## Boundary guard

Only the generic writer's audit entries were changed. Its discovery comparison
remains a reviewed source/URL/fingerprint metadata query. Eight obsolete approvals
were removed with the retired generic raw writer, and a regression confirms that
reintroducing the former raw insert now requires review. Unrelated approvals,
producer ownership, thresholds and permission rules remain unchanged.

## PostgreSQL regression proof

The eleven new `SourceObservationStorageTest` scenarios cover:

1. Both generic branches in inline-only and mixed modes preserve input documents,
   run/observation/source/document identities and original text.
2. Repeated real checks and independent sources share content bytes while retaining
   distinct history and document references.
3. Two heavy files in one observation retain both references/slots. Changed bytes
   later served at the same URL retain old references and update only the latest
   source-document ledger.
4. Changed text, parser metadata, validation policy/evidence, source authority and
   document identity produce distinct snapshots; only identical literals are shared.
5. Explicitly cleared cursors, errors and completed progress remain real events,
   sharing their unchanged heavy page body.
6. Small metadata remains inline and repeated empty placeholders still coalesce.
7. Typed discovery records bind the right observation in both generic branches,
   including reconstruction of retained heavy act text.
8. Unsupported new input leaves no partial run, observation or content rows.
9. An expired PostgreSQL job lease cannot commit normalized observations.
10. Existing classification, role citations, identity and details match before/after
    enabling normalization in the private test database.
11. Actual PostgreSQL failure triggers at 14 stages—run, blob, snapshot, string slots,
    observation, listing key, immutable document reference, queued handoff, latest
    document version/change, retry, source checkpoint, manifest and resource—roll
    back the entire persistence attempt. Pre-existing text, source records,
    references, saved concurso, user and versions remain unchanged. A subsequent
    successful attempt retains its exact references and queued observation ID.

Existing `test_observation_dedup.py` was not edited. Its repeated-evidence tests,
source inventory, source/document-reference suites, parent-source locking,
reclassification, backfill/commit fences, chat context and typed-discovery tests
passed. No acceptance threshold, trigger, source permission or retry budget was
weakened. The failure triggers apply only to synthetic private test schemas.

Exact completed run output:

```text
focused.log:
Ran 37 tests in 66.140s
OK

continuation.log:
Ran 38 tests in 152.619s
OK

closing.log:
Ran 24 tests in 72.140s
OK

references-final.log:
Ran 1 test in 2.058s
OK
```

No skips occurred. These runs intentionally overlap reference/dedup cases; their
sum is not a count of distinct tests. The latter runs qualify the stronger
pre-existing-data rollback case, retired-insert guard, expired lease and two-file
history case. This is selected integration validation, not the full repository
suite or live deployment validation.

## Isolation and retained evidence

Remote evidence: `/home/iaia/dentro-st08-20261115T140000Z`.
Local evidence: `/private/tmp/dentro-st08-20261115`.
Existing images were reused in a new internal Docker network with PostgreSQL 16.14,
no published ports, no GPU devices and no production credentials. The runner was
limited to 1.5 CPU/3 GiB; the task database to 0.5 CPU/768 MiB. Source mounts were
read-only. Runs were each capped at nine minutes and all completed below three
minutes. No packages were installed. Normalized mode was set only in private test
schemas, not in any live service or production storage-control row.

`source-verification.json` confirms all seven tested source/fixture hashes match
this checkout, including unchanged canonical storage/reference guards.
`git diff --check` passed; changed Python sources parse successfully. The Mac's
boundary guard also passed: `Ran 8 tests in 2.037s`, `OK`.

The task-only PostgreSQL container was stopped at close. Its data, schemas and
logs remain saved; no test storage or historical artifacts were deleted.
All pre-existing application/GPU containers kept their identities, running/stopped
states and PIDs. The previously documented `dentro-database-backup-1` restart count
increased from 78 to 79 while remaining running, with a corresponding PID/start
change. No task command targeted that service; the recurring issue was recorded
rather than changed outside ST08. Exact before/after records are retained in
`services-before.json`, `services-after.json` and `service-verification.json`.
No unrelated containers were added. No host-wide Docker/NVIDIA/systemd operation,
live database mutation, deployment or normalized-write activation occurred.
