# Verified legacy-job retirement maintenance

These commands are **backend maintenance tools**, with JSON output on the terminal. There is no browser control for them. They are implemented and tested locally; this document does not authorize a live cutover or claim deployment.

Run from the repository root with `PYTHONPATH=backend`, the pinned release code and an existing `DATABASE_URL` supplied securely by the environment. Apply requires database-owner maintenance credentials. Do not put passwords in arguments or reports. PostgreSQL is the runtime store; existing immutable M01 SQLite manifests remain supported artifacts, not a runtime database fallback.

## Required evidence

Before applying, P06 must have registered a **completed** frozen M01 manifest, verified against its trusted frozen source. P06 records the selected candidates and representative identities in `ingestion_registered_manifests` and positive inspection receipts in `ingestion_retirement_selections`. A free-text reason or an arbitrary manifest file is insufficient.

P07 must have retained the actual destination and created each paused continuity obligation in `ingestion_destination_continuity`. Both `shared-resources` and `catalog-publication` must already be paused at the exact expected epochs, and active legacy leases must have drained. These commands do not pause routes, stage obligations, increase retry allowances, perform extraction or activate processing.

The owner can locate existing IDs without reading document bodies:

```sql
SELECT m.id AS registration_id, s.candidate_id, c.id AS obligation_id, c.state
FROM ingestion_registered_manifests m
JOIN ingestion_retirement_selections s ON s.manifest_id=m.id
JOIN ingestion_destination_continuity c ON c.selection_id=s.id
WHERE m.id = :registration_id AND s.disposition='replacement_proven';
```

`:registration_id` denotes a bound SQL parameter, not a literal psql command. A matching row is only a way to find the recorded IDs; apply rechecks permission, source, originals, destination, ownership and continuity in its cancellation transaction. Stale evidence causes refusal or deferral.

## Preview, apply and resume

In the examples below, `REGISTRATION_ID`, `CANDIDATE_ID` and `OBLIGATION_ID` are placeholders for the recorded IDs. `cohort-retirement` is an example operator-chosen stable migration name. Use the **same name, registration and reason** for every batch. Supply the raw name without the internally stored `jobs:` prefix.

Read-only preview, examining only the registered selection (maximum 1,000 members):

```sh
PYTHONPATH=backend python -m app.ingestion_migrate retirement-preview \
  --migration-id cohort-retirement --registration-id REGISTRATION_ID \
  --continuity CANDIDATE_ID=OBLIGATION_ID --batch-size 25
```

Preview authenticates the stored manifest and reports membership, saved outcomes and the next bounded batch. `writes: 0` means it changes no database rows, schema, jobs, routes or authorization proofs. It does **not** claim that supplied continuity proofs are currently valid: `proofs_revalidated` is false. A temporary private manifest copy is removed after authentication.

Apply exactly one batch, between 1 and 1,000 candidates:

```sh
PYTHONPATH=backend python -m app.ingestion_migrate retire-jobs \
  --migration-id cohort-retirement --registration-id REGISTRATION_ID \
  --continuity CANDIDATE_ID=OBLIGATION_ID --batch-size 25 \
  --reason 'Verified replacement with retained continuity'
```

Repeat `--continuity` once per supplied candidate; split at the last `=` so candidate IDs containing `=` remain usable. An omitted proof defers that candidate and leaves its job unchanged. Unknown obligations or foreign candidates fail safely. Unsupported job kinds remain deferred and are listed in `unknown_kinds`; they are never automatically excluded.

Resume after interruption by repeating the command with `--resume`:

```sh
PYTHONPATH=backend python -m app.ingestion_migrate retire-jobs --resume \
  --migration-id cohort-retirement --registration-id REGISTRATION_ID \
  --continuity CANDIDATE_ID=OBLIGATION_ID --batch-size 25 \
  --reason 'Verified replacement with retained continuity'
```

`--resume` requires an existing proof-bound plan. Each invocation is one bounded turn; there is no automatic loop. Pending members are scanned first. After that scan, supplied proof IDs can retry deferred members behind the saved cursor. A retry of a committed batch does not retire anything twice, reset destination retry budgets or absorb newer jobs. Historical broad retirement plans require a new, verified migration name and cannot resume under this contract.

Read the saved state of an existing plan without applying:

```sh
PYTHONPATH=backend python -m app.ingestion_migrate retirement-status \
  --migration-id cohort-retirement --registration-id REGISTRATION_ID
```

## Reading results and failures

- `totals.selected`: exact registered membership, not every legacy job or nationwide coverage.
- `totals.examined`: members with a committed retired/deferred outcome; `batch_examined` counts this successful apply turn only.
- `totals.replaced`: retired members whose replacement and continuity passed P08's checks. The replacement may still have pending processing; this is **not** a count of completed extractions or published concursos.
- `totals.retired`: cancelled legacy jobs with original rows and proof receipts committed atomically. `replaced` and `retired` describe the same successful members, not two groups to add together.
- `totals.pending` and `totals.deferred`: unscanned members versus examined members still lacking acceptable current evidence. Deferred jobs remain unchanged. `deferred_ids` identifies them; backend receipts retain the specific reasons.
- `totals.excluded: null`, `exclusion_supported: false`: this command has no exclusion authority or force bypass.
- `totals.failed: 0`: no failed operation is being reported in a successful response. A failed invocation instead exits **2**, emits `status: failed` and `failed: 1` on stderr, and emits no success JSON on stdout. Failure counts are not a durable historical failure ledger.
- `unknown_kinds`: selected kinds outside the current proven retirement support (`contest_attach`, `document_link_attach`).
- `scan_complete` means no unscanned members remain. `complete` additionally requires no deferred members. Neither means the whole ingestion release is approved.
- `batch_committed: true` means P08's bounded transaction committed. Status is reread afterward, so its totals can include another completed maintenance turn.

Schema fingerprint and **all declared ingestion-version markers** must match this release before each maintenance connection can proceed. Checks share the existing schema-migration advisory lock and never run constructor migrations. A mismatch fails before mutation; use a separately reviewed matching-code/schema upgrade. There is no implicit schema repair in preview, apply or resume.

The old `retire-jobs --migration-id NAME --reason TEXT` command fails before opening the database and names the required P06 registration/P07 continuity inputs. Database and filesystem failures suppress raw diagnostics, credentials and document bodies. If connectivity or output fails after a commit, the terminal may not show success: inspect status or retry the **same** migration name rather than creating a different plan.

This phase does not change route ownership, retire live jobs, restore a database or approve deployment. The administrator executes a reviewed maintenance selection; engineering resolves stale evidence or unsupported kinds before any deferred work can be retired.
