# ST13 — Pinned reverse conversion

Implemented against `81842b1` in the clean `codex/v12-pdf-fallbacks` checkout on
2026-11-15. Time box: 18:03:36–18:48:36 UTC. This is implementation and isolated
PostgreSQL qualification only. No original dataset, live service, recovery copy
or backup archive was reversed, restored, deleted or deployed.

## Implemented rollback boundary

Additive schema 66 was the next free registered version. It adds independent
rollback checkpoints, immutable turn receipts and immutable per-row attempt
receipts. Forward conversion and planning identities, cursors and receipts stay
intact. No historical schema migration was changed and startup performs no
history scan or automatic reverse conversion.

The strongest simpler alternative was restoring the saved database wholesale.
That would replace newer profiles, saved concursos and document processing.
This worker instead changes only a verified observation's storage representation,
using its current observation/run/source identity and pinned conversion witness.

Each bounded turn reconstructs exact original UTF-8 JSON outside write locks,
using the existing verified loader and codec. A referenced row must match its
successful forward-conversion receipt: original hash, snapshot, generation,
run/source, checked time and source status. The original migration must still
own a snapshot pin. Newer or unowned bindings/origins become explicit unresolved
engineering issues; the worker does not silently adopt and undo a newer result.
Already-inline rows are verified and left unchanged.

At commit, the canonical storage helper rechecks the exact observation token,
takes the existing control/snapshot/blob try-locks and re-verifies the pinned
immutable snapshot against the prepared original bytes. Missing or corrupt
shared content is not recreated, repaired or treated as an empty template.
Only `payload` and its representation fields are restored to inline format;
the existing binding trigger increments storage generation. Original observation
IDs, run IDs, URLs, document-reference tuples and semantic evidence stay intact.
The existing generation-bound listing key is retained for the restored bytes.

The reverse primitive preserves a shorter caller lock timeout and caps its own
unexpected lock wait at 100 ms. A regression trigger verifies the actual budget
during the update, rather than checking only its restored value afterward.

Bindings, new listing keys, rollback receipts and cursor commit atomically.
Pins, blobs, snapshots and manifests are retained after success. There is no
retention/deletion operation. Failure on a later row rolls back earlier rows in
that batch. Only after full rollback may a new transaction journal the failed
row; it never retains successful earlier writes inside a savepoint.

Stable turn receipts coalesce duplicate post-commit retries. Per-row race attempts
are durable and capped at three, optionally lowered at rollback start; restarts
cannot reset them. Exhaustion preserves the current row as unresolved. A fresh
turn can checkpoint past the retained issue, but status does not report the
scope as successfully reversed. Limits remain 100 rows / 32 MiB per turn and
20 turns / 120 seconds per CLI invocation, with bounded database statements,
connection waits and nonblocking checkpoint acquisition.

## Mode transition and compatibility gate

`reverse-start` requires the exact expected control revision, operator identity
and a nonempty maintenance receipt. It verifies candidate/source/policy identity,
takes the exclusive control try-lock and atomically changes the candidate to
`rollback_compatible` while creating the rollback checkpoint. The forward
conversion revision and retry limit are frozen. A running producer's shared
control lock prevents the transition from straddling a storage commit.

In this mode capable readers continue to load both inline and referenced rows.
Capable producers write new inline observations and forward conversion is
blocked. A partial reverse does not prevent another capable reader from using
the remaining pinned referenced observations.

The database now rejects `inline_only` mode while *any* referenced observation
remains, across every source and beyond the current migration ceiling. That
guard takes the same exclusive control try-lock before checking, so a producer
cannot introduce an unseen binding across the downgrade. The persisted required
capability cannot be changed to a pre-storage value. Rollback selection also
rejects an incompatible `reader_capability` before changing mode or checkpoint.

These are tested database-mode and rollback-selection gates, not a claim that
an old process with unrestricted owner credentials is prevented from issuing
arbitrary SELECT or DDL. Actual deployed process/role separation remains ST14's
explicit gate. A caller's capable label is not a runtime-binary qualification.
Even when all referenced bindings are gone, this card does not authorize an old
binary: independent whole-copy/reference/runtime qualification still applies.

## CLI and status

`tools/normalize_observations.py` adds `reverse-start`, `reverse` and
`reverse-status`, using the same explicit candidate/source/policy identity as the
plan. `reverse-start` additionally requires `--control-revision`, `--actor` and
`--receipt-json`; its optional `--attempts` cannot reset an existing budget.
`reverse` requires an exact `--cursor`, with at most 20 `--batches`.
`reverse-status` can recover a lost post-commit cursor without supplying one,
reports bounded engineering issues with `--issues-after` pagination, and shows
both scoped progress and the global referenced-row count.

`reverse_complete` describes recorded progress in this fixed scope, not a fresh
whole-database integrity proof. A scope may finish while another source outside
its ceiling still has referenced rows. `pre_storage_binary_allowed` and the
broader `migration_complete` remain false. No browser administration screen or
continuously running service was added; these are bounded worker functions and
CLI commands. No flag on a live database was changed.

## PostgreSQL regression evidence

Remote root: `/home/iaia/dentro-st13-20261115T181100Z`.
Local root: `/private/tmp/dentro-st13-20261115`.
Exact commands are retained as `integration-command.json`, `final-command.json`
and `global-command.json`, together with original logs.

```text
integration.log:
Ran 68 tests in 81.819s
OK

final.log:
Ran 39 tests in 88.197s
OK

global.log:
Ran 1 test in 4.354s
OK

schema-current-twice.log:
Ran 1 test in 13.969s
OK
```

No skips occurred in these selected runs. Counts overlap existing cases and
are not a distinct-test-total or whole-repository claim. The integrated run
covers reverse conversion, the full existing content-store suite, forward
conversion and raw-boundary checks. Closing checks cover the final reverse
cases, ST10 operations/retry enforcement and the boundary guard. Current complete
schema scripts apply twice, and additive reverse DDL preserves existing rows.

The 18 reverse cases cover byte-exact round trips with escaped Unicode/CRLF,
generation increments, independent source/reference identities, concurrent and
post-commit retries, actual CLI/cursor recovery, three durable race attempts,
foreign pins, corruption before and after preparation, late-row/key/receipt
crashes, shorter lock budgets, partial rollback reads/new inline writes, control
lock contention, global versus scoped downgrade, and empty rollback.

Newer profiles, saved-concurso links and private uploads written after
preparation survive. A newer inline enrichment is not overwritten; a newer
referenced binding or changed source is preserved and reported outside the old
conversion witness. Reversing to inline does not reapprove rejected page
selections or make a withheld catalog entry current. Corruption fixtures use
only transaction-local private-owner settings to seed damaged bytes; normal
guards are active when the worker reads/commits. No guard was weakened to pass
a test. No models, PDF extraction or network collection ran.

## Isolation and preservation

Only task-owned PostgreSQL/test containers were created from existing images.
PostgreSQL 16.14 is capped at 0.5 CPU/768 MiB; runners at 1.5 CPU/3 GiB with
read-only source mounts, no GPU devices/model endpoint, and nine-minute run caps.
Every selected run finishes below that cap. No dependency, host setting,
shared GPU configuration, other draft, original archive or live data was changed.
Source-hash and service-state verification are retained with the task receipts.

`source-verification.json` confirms all eight tested application/test/tool/audit
file hashes match the final checkout. Changed Python sources parse successfully
and `git diff --check` passes. Only the task-created PostgreSQL container was
stopped, after every runner exited. Its rows, data directory, source copy and
logs remain retained; no persistent SSH forward was created.

The full before/after inventories are retained in `services-before.json`,
`services-after.json` and `service-verification.json`. Every pre-existing
application/GPU container identity, running/stopped state and PID was unchanged
except the already documented recurring restart of `dentro-database-backup-1`:
its restart counter rose from 91 to 92 while it stayed running. No task command
targeted that service; its PID/start-time change is recorded without modifying
or investigating it outside scope. There were no new unrelated containers,
live schema/mode changes, application deployments or host maintenance operations.
