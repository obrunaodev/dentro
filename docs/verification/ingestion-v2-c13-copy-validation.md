# C13 production-shaped queue preview

## Result

The bounded C13 preview completed on the isolated C12 PostgreSQL copy on
9 November 2026. The copy contains the C12 canary's fixture writes, so it is
production-shaped rather than an exact current production database. The lease
reference time was the original backup's completion time, 8 November 2026 at
22:33:43 in São Paulo. These are historical copy observations, not current live
queue counts or a production cancellation plan.

The source copy contained **3,012,614 jobs** and the completed private
manifest contains the same number. The original job rows, including payload,
state and lease fields, were retained in the manifest. At the reference time:

| Recorded state | Jobs |
| --- | ---: |
| Queued | 2,119,833 |
| Running with an active recorded lease | 8 |
| Dead | 129 |
| Cancelled | 552,736 |
| Succeeded | 339,908 |

The manifest's conservative assessment classifies the eight running jobs as
`live_lease` and all other rows as `ambiguous` under its canonical-association
criteria. That includes already cancelled and succeeded rows; it does **not**
mean all 3,012,606 are outstanding work. For 2,114,451 queued rows a publisher
is recorded, including 1,998,228 with a verified origin-to-publisher lookup.
A publisher and resource alone do not establish the concurso association or
that the work should be executed.

All 1,998,228 queued attachment rows were assessed for exact-payload groups.
The manifest recorded **1,893,896 duplicate candidates**, leaving 104,332
group representatives. This is a separate, overlapping label within the queued
and ambiguous rows; do not add it to those counts. Each recorded pair was
checked for identical parsed payloads while processing. An additional
independent read of the first 1,000 pairs confirmed that both members were
queued attachments with identical payloads. These are not automatically
retired jobs. Live routes, current state and leases must be checked again at
cutover, and the retained work must have a valid destination.

## Verification

```text
PostgreSQL regression checks:
Ran 13 tests in 13.427s

OK

Local manifest checks:
Ran 9 tests in 1.127s

OK

Independent duplicate-pair check:
verified_duplicate_pairs 1000
```

The PostgreSQL tests include one reconciliation for 10,000 provenance paths,
stale-worker fencing after an epoch change, paused-domain and lease checks
before the existing retirement operation, changed-snapshot rejection, and
transaction rollback and resume for both manifest passes.

On the production-shaped copy, `EXPLAIN (ANALYZE, BUFFERS)` for an ID-bounded
1,000-row queue scan used `worker_jobs_pkey`; the observed execution time was
202.815 ms for that sampled batch. The publication-origin lookup plan used the
primary-key indexes for origin, observation, run and resource state. SQLite's
duplicate lookup used the covering `attachments_group` index and its cursor
used the attachment primary-key index. These are sampled plans, not a guarantee
of the same speed on production.

## Boundaries

The copy's autovacuum was disabled to keep its transaction snapshot stable; no
production setting was changed. The isolated copy container is stopped. The
private manifest remains on the bare metal at
`/tmp/dentro-c13-manifest/queue-v5.sqlite`, with mode `0600` inside a private
directory. Neither its contents nor private connection settings are committed.

C13's dry-run manifest and copy validation are complete. No production jobs
were cancelled and no application deployment was performed. The existing bulk
`retire_jobs` function does not consume the per-job manifest. C14 must provide
and rehearse a manifest-aware transition, with current route and lease checks,
before any live retirement. This preview does not prove current source
coverage, current queue size or an ETA for catalog completion.

The alternative of retrying or cancelling the entire old queue was rejected:
it could lose unresolved evidence or reproduce the original amplification.
