# C10: retained-evidence identity repair

The backend exposes a bounded, read-only preview through
`preview_identity_repairs` and `python -m app.ingestion_identity_repair`.
The command uses the existing read-only repository and does not initialize or
migrate the database. Each page scans at most 100 workspace rows and returns a
continuation cursor. Only canonical v2 edition workspaces with a null notice
number are eligible. Unknown or ambiguous numbers remain unchanged.

Each candidate records the existing workspace, old/new notice number, source,
record revision, and hashes of the replayed evidence and workspace. The evidence
hash includes current publisher authority and reader configuration.
`queue_identity_repair` checks that manifest again, captures current route
ownership, and queues ordinary admission. It does not update identity columns
directly. Admission retains identity aliases and uses the existing merge worker
when a canonical edition already exists. A repeated request uses the same
durable job rather than resetting its retry budget.

Read-only evidence previews omit PostgreSQL row locks. Existing write consumers
retain their default locking behavior, and queued repair work revalidates its
authority and record before admission. This is backend maintenance functionality;
there is no new browser interface or automatic scheduler dispatch.

The live database preview completed six pages with zero writes, zero repair
candidates and zero stale-evidence entries. Its receipt is
`ingestion-v2-c10-preview.json`. No live identity changes were applied, and this
code is not deployed.

Bulk regex updates were rejected because they bypass issuer-specific identity,
aliases, saved references and the admission evidence checks.

The adjacent admission/merge suite passed 81 tests in 162.867 seconds. A broader
phase-two recovery run failed in the existing CEFET fixture at its initial listing
assertion (`blocked` versus expected `ready`). The same failure reproduced on the
unchanged starting commit `dc19fda` in one test (2.255 seconds). It was not changed
as part of C10.

Final focused verification (identity repair, notice parsing and authority):

```text
Ran 43 tests in 42.828s

OK
```

SQLite and PostgreSQL cases cover preview without writes, idempotent requests,
manifest tampering, ambiguous headers, alias-preserving merge, saved-reference
resolution, and unchanged archived citation evidence. Tests ran in isolated CPU
containers and a disposable PostgreSQL instance, with no GPU access.
