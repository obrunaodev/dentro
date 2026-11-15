# ST14 continuation — Restricted storage-write interface

Baseline `88af674`, isolated `codex/v12-pdf-fallbacks` checkout.
Window: 2026-11-15 19:14:36–19:59:36 UTC. This receipt closes the handoff's
restricted-write subtask; it does **not** approve the complete ST14 cutover.
No live credentials, grants, data, services or other drafts were changed.
The earlier partial ST14 receipt and its findings remain preserved.

## Implemented boundary

Additive schema 67 was the next free registered version. It installs
`observation_storage_write` and `observation_storage_fence`, with private packet
verification/interning helpers. Startup creates these definitions without
normalizing history, changing mode or creating privileged runtime credentials.

`deploy/sql/storage-write-roles.sql` is an explicit candidate-only provisioning
step. It separates runtime append capability, lossless migration capability and
a non-login executor. Existing unsafe/inherited capability-role definitions are
rejected. No caller becomes a member of the executor role. The executor is
NOSUPERUSER, NOLOGIN, NOCREATEDB, NOCREATEROLE, NOREPLICATION and NOBYPASSRLS.
It owns the two definer entry points, receives only their required table/sequence
permissions, has no schema CREATE permission after provisioning, and has no
validation-decision or storage-control write authority.

The strongest simpler alternative was direct storage/binding UPDATE grants to a
migration login. That allows a caller to attach a different valid snapshot to an
old event without proving losslessness. The new interface verifies content and
the current event at the database boundary instead. It uses built-in PostgreSQL
SHA-256 and JSON support; no package, extension or server model was added.

The codec still prepares outside storage locks. SQL independently checks bounded
packet types, unique-key JSON objects, depth/node limits, the exact supported
policy, eligible string-token thresholds, blob types/lengths/domain hashes,
complete ordered slots, and snapshot identity. It reconstructs original UTF-8
bytes from template spans and string literals and compares them exactly.

To verify that a pointer names its claimed *byte offset*, the verifier builds a
second template with distinct slot markers, parses it once, and checks each
declared JSON pointer against its marker. This avoids reparsing the full template
for every slot. JSON, rather than JSONB, retains the original escape spelling for
the 4 KiB token threshold, including short decoded strings written with many
Unicode escapes. Markers are internal verification input only, never storage
references inferred from user/source JSON.

Verification precedes the new control/snapshot/blob locks. Mutation retains the
existing try-lock protocol and caller transaction. Existing snapshots/blobs must
match their verified identities and bytes; missing/corrupt referenced content
cannot be recreated silently. Event insertion does not publish facts or create
approval decisions. Rebind/reverse requires migration membership derived from
the actual session login, exact generation/binding, current parent source/status/
checked time, and unchanged original hash/length. Reverse additionally requires
the exact pinned root and rollback-compatible mode. An alternate valid snapshot
cannot replace the old event's content.

The read-fence entry point preserves observation/source locking without granting
ordinary migrators arbitrary UPDATE rights just to acquire FOR SHARE locks.
Errors retain the existing storage_changed/storage_contention vocabulary and
whole-caller-transaction rollback/retry accounting. Forward and reverse worker
checkpoints, pins and receipts still commit in that same caller transaction.

## Integration and permissions

The common Python store selects the interface only for explicitly provisioned
non-owner callers. Existing maintenance/schema owners retain their reviewed
owner path. Older isolated schemas without the new function are detected safely;
an absent function does not grant an unqualified non-owner new mutation rights.
Canonical listing keys remain prepared by the existing Python semantic policy
and appended in the same caller transaction, preserving its prior semantics.
Normalized-required mode still rejects a committed binding without its matching
canonical storage evidence. This interface does not create a new validator or
change the existing validation/ownership algorithms.

Runtime and migration groups have no direct content/control/manifest writes.
Application table-wide event mutation is replaced with legacy inline column
permissions; inherited/custom runtime logins therefore cannot set storage
generation/root/format columns directly. The migration group can append pins
and migration receipts and advance their existing guarded checkpoints; it cannot
remove pins/content or read private accounts/validation tables. Global mode
transitions remain separate maintenance operations. Actual service logins are
not provisioned or rotated on the live host by this change.

Rerunning `page-validation-roles.sql` no longer restores table-wide binding grants
where the restricted interface is provisioned. `storage-write-roles.sql` may be
rerun without weakening the separation. Private helper EXECUTE is not public;
the definer search path is pinned to its owning schema before pg_catalog/pg_temp.
Temporary shadow relations do not redirect the privileged write.

This is a backend/database interface only, with no browser administration page.
No policy activation or first referenced row is authorized merely by installing
schema 67 or by observing green isolated tests.

## PostgreSQL qualification and diagnostics

Remote root: `/home/iaia/dentro-st14-write-20261115T192700Z`.
Local root: `/private/tmp/dentro-st14-write-20261115`.
Commands and complete logs are retained with those roots. Tests use actual
non-owner LOGIN roles on an internal, unpublished PostgreSQL 16.14 test container;
they do not rely only on SET ROLE from a superuser connection. Test logins use the
private fixture's trust authentication; production authentication/credentials
are not qualified by that fact. The function executor itself is a restricted
NOLOGIN role, not the test database's superuser.

Early runs passed 8 interface cases, then 11 under the restricted executor.
The complete worker test exposed an INSERT-pin grant being revoked later in
the provisioning script; that ordering was corrected. A broader run also found
older ST04 fixture schemas lacked the optional function, so capability lookup
now checks its existence first. The raw-boundary audit correctly required one
additional reviewed lock-timeout return path; its existing approvals were kept.
An initial harness path had a duplicated task prefix and failed before creating
containers; it was corrected without targeting an existing service. These
diagnostics are not treated as passing qualification.

Coverage includes actual-login inline/normalized append, full non-owner
conversion and reverse workers with journals/pins, same-transaction crash rollback,
strict-mode canonical-index enforcement, alternate-root rebind rejection, stale
parent/read identity, direct/inherited privilege denial, private-data/validation
authority separation, temporary relation shadows, repeated provisioning, and
multi-slot Unicode/escape byte recovery. Corrupt/missing/null/forged blob/slot/
pointer/packet cases cannot leave observations or shared content committed.
The large legacy content-store/forward/reverse suites remain part of regression
qualification; test counts overlap rather than representing unique total coverage.

```text
release.log:
Ran 92 tests in 285.113s
OK

boundary.log:
Ran 3 tests in 6.633s
OK

schema-current-twice.log:
Ran 1 test in 7.472s
OK
```

The 92-case run includes 17 new interface cases and the existing provisioning,
content-store, forward-conversion, reverse-conversion and raw-boundary suites.
The final focused run additionally rejects migration-only callers attempting
runtime append, while preserving runtime append and complete migration/reverse
workers. No skips occurred in these selected passing runs. Existing permission
and publication-fence cases passed in an earlier selected run; this does not
replace ST14's outstanding service-account race/deployment matrix.

The full-schema replay initially hit its unchanged 30-second psql command cap.
That test issued hundreds of individual DDL commits whereas application startup
installs its schema transactionally. The current test now applies both complete
script passes in one transaction, matching application startup; the same timeout
passes. The original timeout log remains retained. No historical migration or
database execution budget was raised to obtain that result.

## Remaining ST14 scope

The write-interface handoff item is implemented. The live API's previously
confirmed superuser login remains unchanged, so production process isolation is
still **not** qualified. Keep first-format-2 cutover blocked until the candidate
service/login inventory, versioned login rollout, schema-owner separation and
old producer/reader credential fencing are completed. Then finish the specified
simultaneous authority races under those actual candidate service accounts.
The positive interface tests here do not replace that whole deployment matrix,
full-copy source/integrity qualification or later performance/retention gates.

## Preservation

Only task-owned test containers were created from existing images. Database cap:
0.5 CPU/768 MiB; runner cap: 1.5 CPU/3 GiB, read-only source, no GPU/model access,
and a nine-minute process ceiling. Original source/candidate copies, private
uploads, existing references, archive files, shared GPU settings and running
application configuration were not modified. No dependency was installed.

`source-verification.json` confirms all nine tested application/test/SQL/audit
file hashes match the final checkout. Changed Python sources parse and
`git diff --check` passes. Only the task-created PostgreSQL container was stopped,
after all runners exited; its rows, data directory, source and logs are retained.
No persistent SSH forward was created.

Before/after inventories and `service-verification.json` preserve the comparison.
All pre-existing application/GPU container identities, states and PIDs were
unchanged except the already documented recurring restart of
`dentro-database-backup-1`, whose counter rose from 96 to 97 while staying running.
No task command targeted that service; its PID/start-time change is recorded
without changing or investigating it outside scope. No unrelated container,
live credential/schema/mode, shared GPU or host-runtime change was introduced.
