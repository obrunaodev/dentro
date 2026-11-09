# C13 queue manifest

## Scope and safety

The C13 tool creates a private SQLite manifest of queue rows from an isolated,
frozen PostgreSQL copy. It does not enqueue, cancel, or change source jobs.
Each record includes the complete original row and an assessment with a reason.
The file is created with mode `0600`; its parent directory and database
credentials must also remain private. The manifest is an engineering tool and
has no browser interface.

The CLI requires `DENTRO_C13_ISOLATED_COPY=1` and `PGHOST=127.0.0.1`; its
database connection is read-only. Run it in the network namespace of the
isolated copy, not in the production database's namespace. Disable or stop all
writers on the copy, including copy-local autovacuum, before capture. The
PostgreSQL transaction snapshot is saved at creation and checked on each
resumed batch. Any changed snapshot aborts further capture. This is a
conservative guard: unrelated transactions may require a fresh manifest too.
SQLite fixture inputs require the caller to keep the database frozen.

`--snapshot-id` labels the particular frozen copy; `--as-of` is the explicit
Unix timestamp used to decide whether a lease is active. For a backup, use the
appropriate backup observation time and report its limitations: this says what
the copy showed at that time, not what is running in production now. Capture
ends at the maximum job ID present at creation. Batches and their cursor commit
atomically, and rerunning a completed batch is a no-op.

## Assessment

- `live_lease` means a running job's recorded lease had not expired at the
  assessment time. An invalid payload cannot hide this status.
- `necessary` requires a queued canonical association with a pending generation,
  matching ownership receipt, and current v2 source and shared-resource epochs.
- `already_applied` means the canonical association's desired and applied
  generations match under the same ownership checks.
- `ambiguous` means the available evidence does not justify one of those
  conclusions. A known publisher or matching URL does not by itself prove which
  concurso owns a file. Where available, the manifest also retains the
  publication origin and resource generation used to identify the publisher.

After all job rows have been captured, a second resumable pass records duplicate
**candidates** separately. It groups only queued legacy attachment jobs with
identical complete payloads. These two legacy job kinds use the same attachment
handler. Different origin keys, resource keys, payloads, or ownership fences
remain separate. The earliest available job, then the lowest ID, is retained in
the candidate group. Hash matches are checked against the actual payload. These
are not cancellation approvals: the queue, lease and route conditions must be
checked again during a controlled cutover, and unresolved evidence must remain.

The existing `retire_jobs` function still operates on broad job kinds. It is not
driven by this per-job manifest and must not be used as a substitute for a
manifest-aware cutover. C14 must exercise an actual safe transition and rollback
before any live retirement or deployment.

## Commands

Inside the isolated worker container, using an existing private `/out` mount:

```sh
python tools/c13_queue_manifest.py create --manifest /out/queue.sqlite \
  --snapshot-id COPY_ID --as-of UNIX_TIME
python tools/c13_queue_manifest.py batch --manifest /out/queue.sqlite \
  --snapshot-id COPY_ID --limit 1000 --max-batches 50
python tools/c13_queue_manifest.py duplicates --manifest /out/queue.sqlite \
  --snapshot-id COPY_ID --limit 1000 --max-batches 50
python tools/c13_queue_manifest.py summary --manifest /out/queue.sqlite \
  --snapshot-id COPY_ID
```

Repeat `batch` until `complete` is true, then repeat `duplicates` until its
`complete` is true. The summary groups by classification, kind and state;
publisher and generation evidence remain on individual manifest records.
Summary counts include terminal states; duplicate
candidates are a separate count and overlap with those job classifications.
`COPY_ID` and `UNIX_TIME` are operator-supplied values, not literal defaults.
The tool does not infer a nationwide completion estimate from this queue.
