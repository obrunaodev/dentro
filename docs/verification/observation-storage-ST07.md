# ST07 — Catalog, chat and remaining observation readers

**ST07 reader acceptance is closed on the isolated test environment. Nothing was deployed.**
Later normalized-writer and recovery/transfer release gates remain explicit.

Started 2026-11-15 12:40:04 UTC; deadline 13:25:04 UTC. Baseline: `9ecbb41` on
`codex/v12-pdf-fallbacks`, initially clean. This task uses the existing isolated
checkout `/Users/bruno/projects/dentro-v12-pdf-fallbacks`; the main checkout and
other drafts remain untouched. No schema change, package installation, production
normalization, deployment or GPU/model execution is part of this task.

## Implementation

- `observation_consumers` resolves verified original observation bytes, retaining
  database IDs, run/source identity and timestamps. It isolates only explicitly
  unreadable storage errors while the transaction is still active. Stale tokens,
  contention and an aborted transaction are not converted to missing evidence.
- Catalog projections and file-snapshot reads recheck the existing canonical
  approval/revision contract. A stale exported snapshot cannot resurrect a
  rejected automatic publication. Manual review and v2 ownership rules are retained.
- Publication history resolves original JSON rather than the physical template.
  Its returned order, original URLs, source bindings and saved references survive
  compaction. If canonical page/source permission is lost, history keeps link
  metadata but strips text. A transient deny-only marker prevents PDF cache
  refresh from restoring that withheld text; it is not a persisted approval flag.
- Chat uses the existing approved context readers. After model I/O, the legacy
  route rechecks canonical publication status and refreshed selected documents;
  changed or revoked evidence produces HTTP 409 rather than a stale answer.
  GET/context reads never invoke extraction, a validation worker or a model.
- Discovery inventory and exact-notice reconciliation resolve original bytes.
  Reconciliation keeps the existing source/generation token fence in its existing
  transaction. Unreadable primary or supplementary notice evidence withholds
  dependent catalog output without failing independent valid records.
- Followed publication URLs remain an explicit metadata-only SQL projection.
- The allowlisted AST boundary guard covers `backend/app`, `backend/collectors`
  and `tools`: reviewed SQL/JSON sites may remain; additions, changed SQL/query
  variables/global table names, new decoders and full-table copies require review.
  Fingerprints are stable across Mac Python 3.14 and Linux Python 3.12. This is an
  audited developer contract, not a general-purpose interprocedural security linter.

## Inventory and explicit restrictions

`observation-storage-ST07-boundaries.json` maps every one of ST00's 117 entries:
27 are ST07-owned (23 closed consumers/metadata boundaries and four deliberately
blocked offline-tool entries). The 65 ST05/ST06 entries retain their historical
completion evidence; this receipt does not claim every inherited test was rerun.
The other 25 entries remain explicit producer/offline release blockers under their
original owners. No original inventory or historical receipt was rewritten.

The old `recover_database` rewrite/replace tools now reject any database containing
referenced or unknown observation storage before modifying observations or writing
a receipt. Inline recovery receipts label `hash_scope=original_inline_payload_bytes`.
The offline SQLite importer similarly rejects referenced/unknown storage before
copying anything. These tools are **not** storage-aware recovery/transfer solutions;
they must not be used for normalized recovery. Tests use saved legacy SQLite rows
only; no SQLite runtime or worker fallback was restored.

The 152 reviewed SQL/decoder sites include existing producer boundaries assigned
to ST08–ST10. Their allowlisting records ownership, not qualification to write
normalized production records. Production normalization remains disabled pending
the later producer, migration and release gates.

Alternative considered: transparent SQL-view hydration. Explicit verified reads
were retained because a view would obscure source permission and generation fences
and unnecessarily expand bodies for metadata-only queries.

## Validation and evidence

Final Linux/PostgreSQL 16.14 results, verbatim:

```text
regression-final.log:
Ran 85 tests in 246.532s
OK

closing.log:
Ran 9 tests in 59.611s
OK
```

No skips occurred. The closing run overlaps the guard/offline-import cases and
adds the normalized exact-notice replay, so these numbers are not presented as
94 distinct tests. The 85-test run covers reconciliation, historical source context,
recovery, verified listing, worker/commit races, consumers, API/chat and the guard.
The earlier wider run completed 54 passing API/cache/catalog/concurrency/guard
cases before the now-corrected reconciliation fixture failed; its complete output
is retained as `regression-c.log`, not labelled a passing full run. This is not a
full-repository test-suite or live-browser visual-validation claim. Browser-facing
behavior was exercised through real ASGI HTTP routes, cookies and PostgreSQL.

The Mac Python 3.14 guard result was also `Ran 7 tests in 2.146s`, `OK`.
All changed Python files parsed; `git diff --check` passed.
`source-verification.json` confirms all 15 tested source/test/manifest file hashes
match the final checkout. Historical matrix entries distinguish inherited evidence
from these reproduced tests.

Local retained evidence:
`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st07-achk9om6`.
Only the task database was stopped at close; test schemas, original test rows,
container files and all logs remain saved. No test storage was deleted.

Container identity/state inventory found all existing application/GPU containers
unchanged. The existing `dentro-database-backup-1` restart count rose from 75 to 76
while remaining running; its PID/start time changed accordingly. ST06 already
recorded this recurring backup-container problem. ST07 issued no commands to that
container and did not investigate or repair it outside scope. Exact before/after
records are retained in `services-before.json`, `services-after.json` and
`service-verification.json`. No unrelated containers were created.

Isolated evidence root on iaia:
`/home/iaia/dentro-st07-validation-20261115T125400Z`.
The task created its own internal Docker network and PostgreSQL 16.14 database,
using existing images only. No ports or GPU devices are published to the runner.
Limits: runner 1.5 CPU/3 GiB, database 0.5 CPU/768 MiB. All rows are synthetic and
schemas private. Source mounts are read-only; no production credentials are used.
The test capability flag enables mocked chat routes only, not a live model.

Diagnosis logs are retained. Initial guard tests exposed Python-version AST
serialization and a changed decoder-count expectation, both corrected. A corruption
fixture used an unescaped SQL percent expression, subsequently replaced by `strpos`.
The first broad API attempt used the paused-agent capability flag; the corrected
isolated runner enables API capability while keeping model I/O mocked and GPU
access unavailable. These are test-harness corrections, not relaxed application
approval or permission rules.

A broader run also exposed an older reconciliation fixture's use of SQLite-only
`lastrowid` on an observation insert. It now uses PostgreSQL `RETURNING id`.
An unchanged older SQLite migration fixture tried to run the retired SQLite worker
and failed with `Worker evidence requires PostgreSQL`. That fixture was not used as
proof of a runtime fallback; a new saved-row offline-import regression covers IDs,
original text, saved references and private profile preservation without executing
a SQLite worker. The obsolete fixture remains an explicitly recorded test-suite
limitation outside this phase's application changes.
