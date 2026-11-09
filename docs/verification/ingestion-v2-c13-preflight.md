# C13 backlog preflight

This is an investigation, not a completed migration or an authorization to
retire production jobs. The C12 replacement copy was used read-only for the
query plan; production queue rows were not cancelled.

`retire_jobs` in `backend/app/ingestion_retirement.py` records the full old row,
requires paused ownership routes and drained leases, and processes a bounded
ID-ordered batch. Its current selection is based on legacy task kinds and state.
The supplied reason is not per-job evidence that the work is obsolete. C13
therefore still needs a reproducible dry-run manifest that distinguishes
necessary, obsolete, ambiguous and actively leased work before this retirement
function is safe to use for the transition.

On the production-shaped PostgreSQL copy, the planner chose an index scan on
`worker_jobs_pkey` for the following keyset query:

```sql
EXPLAIN SELECT id,kind,state,payload FROM worker_jobs
WHERE id > '50000000' ORDER BY id LIMIT 100;
```

This is a planner estimate, not an execution-time measurement or proof that
more selective C13 classification queries use an appropriate index. The
manifest, identity/generation classification, reproducibility, lease fencing,
and production-shaped performance checks are still outstanding.

The alternative of calling the existing bulk retirement with a general reason
was rejected because it does not establish that each affected job is obsolete.
