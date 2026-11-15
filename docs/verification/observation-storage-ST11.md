# ST11 — Bounded observation-storage planning

Implemented against `cf9b6dc` in the clean `codex/v12-pdf-fallbacks` checkout on
2026-11-15. Time box: 16:48:37–17:33:37 UTC. This card implements planning and
its CLI/ledger only; it does not convert observations, activate a write mode,
complete P12, qualify a full candidate, or deploy anything.

## Implemented contract

Additive schema 64 was the next free registered version. The dedicated
`observation_storage_migrations` namespace freezes candidate identity, retained
source-receipt identity, codec policy, maximum observation ID and row/byte limits.
The candidate records the supplied label plus PostgreSQL system identifier,
database name/OID and schema name/OID. Updates cannot replace that identity,
increase the ceiling, rewind the cursor, or skip a checkpoint revision.

The strongest alternative was reusing `ingestion_migrations` directly. Existing
resource-migration commands can update that table's cursor/counts by ID, so a
separate namespace avoids letting an unrelated command overwrite this contract.
No existing migration, old receipt or historical schema version was altered.

The planner reads ascending observation IDs greater than its cursor and at or
below its fixed ceiling, with at most 100 metadata rows per turn. It never uses
OFFSET. It reserves original input bytes before loading each supported row and
prepares at most 32 MiB per turn. Lower limits are frozen when the plan starts;
higher limits are rejected. Oversized inputs are recorded without fetching their
body. Referenced rows use the existing verified reconstruction path, never their
compact template as full evidence. Unsupported JSON shapes/duplicate keys,
missing content, integrity errors and oversize records retain their original row
and an explicit engineering-owned unresolved reason.

Tokenization and assessment happen before write locks. Commit uses a nonblocking
planner lock and verifies the unchanged checkpoint revision/candidate, then the
existing observation/source/storage token. Stale preparation aborts the complete
turn; it does not leave receipts or advance the cursor. Per-row planning receipts,
pins for already-referenced snapshots and the cursor commit atomically. Planning
receipts are immutable and contain identities/hashes/counts, not extracted bodies.
Predicted new snapshots are not interned or pinned before actual conversion.

Outcomes distinguish `would_normalize`, `inline_small`, `already_normalized` and
`unresolved`. These are planning results, not conversion success receipts.
`planning_complete` means no IDs remain before the fixed ceiling;
`migration_complete` stays false in this implementation, even on an empty plan.

The CLI caps each invocation at 20 turns and 120 seconds, using an actual process
deadline as well as cooperative preparation checks. Database statements have a
five-second timeout; commit lock waits have a 100 ms timeout/nonblocking fences.
There is no automatic contention retry loop. Completed turns remain resumable
after an exception or process stop. Status can recover the latest cursor if a
post-commit response was lost; planning still requires the exact expected cursor.

## CLI ownership and safety

`tools/normalize_observations.py` provides `start`, `plan` and `status`.
All require an explicitly identified candidate and retained source receipt.
`--source` identifies the original database/backup receipt, not a Diário Oficial
or publication URL. `start` returns the migration ID, policy, ceiling and limits.
`plan` requires that migration ID, policy and expected cursor. `--dry-run` prepares
only the next bounded turn, without writing receipts, pins or cursor changes.
`status` reports remaining rows, identity/limits, outcome counts and at most 100
unresolved IDs/reasons; `--issues-after` pages that issue list by observation ID.
Its cursor argument is optional for recovering a lost response, and checked
exactly if supplied. There is no browser administration page for this feature.

The CLI opens an existing database without invoking application startup/schema
migrations. Schema 64 must already be installed on the selected candidate. The
maintenance account needs access to `pg_control_system()`; runtime-role grants
were not loosened. Read-only preparation/status transactions provide an additional
database-enforced barrier against modifying application data during dry-run.

These identity checks prevent accidental resume against a different namespace or
source/policy/cursor; they do not prove backup provenance or a stable source copy.
ST16 must still qualify the actual frozen candidate, including the existing
COLD-01 gate. A ceiling is not a snapshot of in-flight lower-ID inserts: a complete
copy rehearsal must use the verified quiescent candidate, not a live changing
table. This card makes no whole-copy completeness or recovery claim.

## PostgreSQL regression evidence

Remote evidence root:
`/home/iaia/dentro-st11-20261115T165400Z`.
Local evidence root: `/private/tmp/dentro-st11-20261115`.

The bounded runner commands are retained as `complete-command.json` and
`resume-command.json`. They use the existing runtime image, Python 3.12 and
PostgreSQL 16.14 against only the task-created private database. The integrated
run executes `test_observation_storage_migration`, `test_observation_content`,
`test_observation_read_guard` and `test_observation_operations`.

```text
complete.log:
Ran 65 tests in 122.542s
OK

schema-current-twice.log:
Ran 1 test in 7.953s
OK

resume.log:
Ran 23 tests in 33.268s
OK

cli-recovery.log:
Ran 1 test in 29.513s
OK
```

The closing planner/boundary run covers the final status-recovery addition;
the last focused case also executes the CLI without an expected cursor to recover
the committed checkpoint. No skips occurred in these successful selected runs.
Runs overlap existing cases and are not a whole-repository qualification claim.

Coverage includes gaps/mixed formats, new IDs beyond the frozen ceiling, an
empty table, raw changes after preparation, two concurrent planner connections,
exact candidate/source/policy/cursor rejection, row/byte/batch limits, checkpoint
failure rollback including pins, additive DDL twice, and CLI dry-run/status.
Fixtures retain actual document-reference rows from two independent sources,
saved-user links, a private document and an active leased job. Their rows and
observation bytes remain equal before/after planning. A 33 MiB input remains
unchanged and unresolved; it is not loaded as prepared input or called converted.

Diagnostic logs are preserved. The first broader run lacked a codec JSON fixture
in its source mount; copying that existing fixture fixed test setup. A proposed
syntactically invalid JSON fixture was rejected by the existing JSON expression
indexes, even before the planner could read it. That fixture was replaced by a
valid legacy JSON value with an unsupported root shape, alongside duplicate-key
coverage. No application guard, index or validation rule was weakened.

## Isolation and preservation

No package, live source data, shared GPU configuration or unrelated draft was
changed. Only task-owned containers were created, with no published database
port or GPU devices. The database is capped at 0.5 CPU/768 MiB; runners at 1.5
CPU/3 GiB, with read-only source mounts and nine-minute process budgets. All
verification runs finish below that bound. The original backup/recovery copies
and other project services are outside this task's command targets.

The observation-access manifest adds only the reviewed bounded metadata,
ceiling/count and planner-ledger boundaries; content reads still go through the
canonical verified loader. Existing observation SQL approvals remain unchanged.

`source-verification.json` confirms all seven tested application, test, tool and
manifest hashes match the final checkout. Changed Python sources parse and
`git diff --check` passes. The PostgreSQL container was stopped only after every
task runner exited; its rows, data directory, source and logs remain retained.
No persistent SSH forward was created.

`services-before.json`, `services-after.json` and `service-verification.json`
retain the complete comparison. All pre-existing application/GPU container
identities, running/stopped states and PIDs were unchanged except the already
documented recurring restart of `dentro-database-backup-1`: its counter rose from
87 to 88 while it remained running. No task command targeted that service; its
PID/start-time change is recorded without altering or investigating it outside
scope. No new unrelated containers or live configuration changes occurred.
