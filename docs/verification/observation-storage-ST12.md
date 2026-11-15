# ST12 — Bounded historical conversion worker

Implemented against `74d67c8` in the clean `codex/v12-pdf-fallbacks` checkout on
2026-11-15. Time box: 17:15:17–18:00:17 UTC. Scope is worker/CLI implementation
and isolated PostgreSQL qualification. No original source/candidate, live data,
backup archive or running application was migrated or deployed.

## Implementation

Additive schema 65 was the next free registered version. It adds a conversion
checkpoint, immutable per-turn receipts and immutable per-row attempt receipts,
all under `observation_storage_*`. ST11's planning identity, fixed ceiling,
limits, cursor and original planning receipts remain unchanged. Conversion has
its own cursor and revision, starting at zero under the same frozen candidate,
source-receipt and codec-policy identity.

The strongest simpler alternative was overwriting ST11's planning outcomes with
conversion outcomes. That would erase the original assessment and mix two
different checkpoints. Separate small journals retain both histories and make
post-commit retries provable without another document copy or a new source run.

Preparation reads only the next ascending keyset batch, reuses ST11's metadata
selector, and loads original bytes through the canonical verified loader. The
existing codec/store prepares immutable content outside write locks. Each turn
retains its exact observation/run/source identity, original raw hash/length,
storage binding/generation, mode/policy revision and checkpoint revision.

Commit uses bounded/nonblocking locks and the existing observation/source token
fence. `store_observation(..., expected=token)` rechecks the original raw bytes
and binding, interns or verifies immutable shared content, and changes only the
physical representation fields plus the existing storage generation/listing key.
It does not insert another observation or source run. Document-reference guards
remain enabled; no reference IDs are remapped. Snapshot pins, per-row outcomes,
turn receipt and checkpoint commit with the bindings in one transaction.

Outcomes are `converted`, `unchanged_small`, `already_converted`, `raced`, and
`unresolved`. Receipts retain input identity/hash/length and resulting storage
generation/root; they do not retain another extracted document body. Referenced
inputs are fully verified, and corrupt/missing content never falls back to its
compact template. Inline-small and unsupported historical rows retain their
original payload. Supported already-converted rows keep their original binding.

## Failure and retry contract

If any row loses its fence, the entire conversion transaction rolls back,
including successful earlier rows in that batch. Only after that rollback does
a fresh bounded transaction journal the failed row and advance the conversion
revision while retaining the original cursor. It never continues inside a
savepoint with earlier content writes/locks retained.

A stable turn key includes the migration/revision/cursor, control revision and
prepared input identities. Repeating a committed turn returns the original
receipt without another binding, checkpoint increment or attempt. A process
restart can recover the committed cursor using `conversion-status` without
supplying a potentially lost expected cursor.

CAS races have a persisted per-row budget of at most three attempts, optionally
lowered at conversion start. Restarting or starting the same conversion again
cannot reset it. A race is re-prepared on the next bounded turn; the last failed
attempt becomes an explicit unresolved engineering blocker. A later turn can
checkpoint past that retained blocker without attempting it indefinitely, while
status keeps conversion completeness false. Integrity/unsupported/budget failures
are unresolved, not advertised as successful conversions. Contention and other
database errors stop the invocation rather than creating an unbounded retry loop.

Limits remain at most 100 rows / 32 MiB prepared original input per transaction,
20 turns / 120 seconds per CLI invocation. Database statements have a five-second
timeout and conversion lock waits a 100 ms limit or NOWAIT/try-lock behavior.
Oversized input is identified from metadata without loading or truncating it.
The CLI retains the actual invocation alarm and five-second connection timeout.

## CLI and release boundaries

`tools/normalize_observations.py` now also exposes:

- `convert-start`: create/resume the conversion checkpoint for an existing plan;
  optional `--attempts` lowers its immutable race-attempt limit.
- `convert`: require the exact conversion `--cursor` and run at most the supplied
  `--batches` (maximum 20).
- `conversion-status`: recover/report the latest cursor, latest per-row outcomes,
  remaining IDs and up to 100 engineering issues; `--issues-after` pages issues.

Each action verifies explicit candidate/source receipt/policy identity. Planning
`--dry-run` remains read-only and unchanged. There is no new browser interface
or continuously running service in this card; these are bounded worker functions
and CLI entry points. No queue kind, job lease, retry budget of an existing job,
discovery checkpoint, PDF processing stage or publication decision is changed.

Conversion requires an already qualified `mixed` or `normalized_required` mode
with the exact persisted write policy. The worker does not enable that mode.
Changing mode/policy after preparation stops stale work. ST14 must still qualify
runtime/migration roles and shared consumers before any live activation; these
positive fixtures use the isolated database owner. ST16's stable-candidate and
provenance gates remain open. The fixed ceiling is not a substitute for a frozen
source, particularly for lower-ID inserts that commit out of order.

`conversion_complete` reports that the recorded scope has no remaining IDs or
latest unresolved/raced outcomes. It is not an independent whole-copy integrity
proof or a claim that subsequent enrichment cannot change a row. The broader
`migration_complete` remains false; full-copy conversion, reverse/recovery and
deployment qualification belong to later cards. Nothing here completes P12.

## PostgreSQL regression evidence

Remote root: `/home/iaia/dentro-st12-20261115T172100Z`.
Local root: `/private/tmp/dentro-st12-20261115`.
Exact bounded runner commands are retained in `integration-command.json`,
`final-command.json` and `strict-command.json`.

```text
integration.log:
Ran 44 tests in 76.003s
OK

final.log:
Ran 27 tests in 126.820s
OK

schema-current-twice.log:
Ran 1 test in 33.041s
OK

strict.log:
Ran 2 tests in 7.327s
OK
```

The integrated run covers conversion, the ST11 planner, existing publication
commit fences and the observation boundary guard. The closing run covers the
final conversion tests plus ST10 operation/retry enforcement. Runs overlap and
are not a whole-repository or distinct-test-total claim. The final focused run
also verifies conversion under `normalized_required` enforcement and preservation
of rejected current page selections. No skips occurred in these selected runs.

Tests prove two independent origins retain their original observation/run IDs
and document-reference tuples while sharing one blob/snapshot. Every converted
witness reconstructs the exact original bytes and receipt SHA/length, including
Unicode escaping, formatting and trailing newline. Private uploads, saved links,
an active leased job, source-run data and planning identity remain unchanged.

Failure injection covers a later observation after an earlier conversion, pin
insertion and turn-receipt insertion; all earlier content/bindings roll back.
Other cases cover duplicate concurrent turns, post-commit retry, fresh text/source
after CAS loss, persisted race exhaustion/restart, mixed no-ops, fixed ceiling,
corruption before/during conversion, byte budgets, empty turns and actual CLI
conversion/cursor recovery. Rejected current page selections remain rejected;
conversion neither creates approval decisions nor makes a withheld catalog
entry current. Unresolved duplicate-key JSON remains available through its same
legacy reader behavior, without changing its stored bytes.

The first run exposed a test failpoint that referenced `NEW.id` for pin/turn
records without that column. The fixture now dispatches by table before reading
that field. No application guard was disabled to make a test pass. Privileged
corruption fixtures use transaction-local replication settings only to seed
damaged shared bytes, following the existing store tests; conversion/read checks
run with normal guards active. Original diagnostic logs are retained.

## Preservation

Only task-owned PostgreSQL and test-runner containers were created from existing
images. PostgreSQL 16.14 is limited to 0.5 CPU/768 MiB; runners to 1.5 CPU/3 GiB,
read-only source mounts, no GPU devices/model endpoint and nine-minute caps.
All selected runs finish below that bound. No package, host configuration,
shared GPU setting, other draft, original backup or live data was changed.

`source-verification.json` confirms all seven tested application/test/tool/audit
file hashes match the final checkout. Changed Python sources parse successfully
and `git diff --check` passes. Only the task-created PostgreSQL container was
stopped, after all task runners exited; its rows, data directory, source copy and
logs remain retained. No persistent SSH forward was created.

`service-verification.json` records `services_unchanged: true`: all pre-existing
container identities, running/stopped states, PIDs, start times and restart
counters matched the before snapshot. There were no new unrelated containers.
The full snapshots are retained in `services-before.json` and
`services-after.json`. No application deployment, host/runtime maintenance,
background source migration, OCR or GPU/model work was performed.
