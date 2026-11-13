# V12 production-copy continuation — 13 November 2026

Started at 12:34:55 BRT (15:34:55 UTC), with a 45-minute limit ending at 13:19:55 BRT. The final task controller stopped its containers at approximately 13:15:41 BRT, before the deadline. The scope is the existing durable isolated schema-36 database and the V12 verification runner. Live data, running applications, GPU workloads and other drafts are excluded.

## Resume fix and regressions

Commit `16724d0521f6d2b636d35b97f160d238cf950d91` fixes an additional acceptance gap: `validation_rehearsal()` previously called native extraction again even when resuming a completed PDF workflow. A new test reproduced `AssertionError: Repeated native extraction` before the change.

The runner now reuses its immutable native candidate only after the selected archive's exact bytes have been verified and its document identity, physical page, installed toolchain and stored text fingerprint match. Missing or cross-document candidates are refused. Reusing the candidate does not grant acceptance: the existing workflow still resolves trusted decisions, route fences and the final current-policy selection from PostgreSQL.

Four PostgreSQL regressions cover reuse without extraction, a missing witness, a changed text fingerprint and a witness belonging to another document. The strongest alternative was to extract the native text on every invocation. It was rejected because the V12 acceptance contract explicitly requires resuming unchanged work without repeating extraction; the stored witness already has an immutable, checked identity.

Final regression command, executed against a new isolated PostgreSQL database with CPU-only workers:

```text
python -m unittest test_v12_pdf_workflow test_v12_retained_pdf_selection test_page_validation_upgrade_rollback test_validation_requirement_loss -v

Ran 76 tests in 312.969s

OK
```

No tests were skipped. Both the original public PDF and the earlier real Docling capture were supplied. The source and tools are mounted read-only; the new test database has no published port, uses a bounded memory-backed data directory, and is separate from the production-copy rehearsal.

An earlier local run reported `Ran 75 tests in 248.730s` and `FAILED (errors=24)` because the Mac's Docker test database hit `psycopg.errors.DiskFull`. That failed run is retained as evidence, not counted as a passing run. The old local test data was preserved and its task-owned PostgreSQL container stopped; no Docker pruning, volume deletion or cleanup of unrelated services was performed. The complete final 76-test run used the fresh isolated database on iaia instead.

## Durable copy and integrity

The resumed database is `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working`. The original verified physical backup was previously promoted into this working directory, so it is not an untouched rollback snapshot. This run creates a separate logical recovery archive before the schema upgrade and records its validation separately.

The first preservation comparison passed against the retained `before.json`: schema 36, original table counts and private-data fingerprints were unchanged. Forced stored-value reads passed for all 130 tables and 458 text/JSON columns in 417.864 seconds.

The full `pg_amcheck --heapallindexed --jobs=2 --verbose` check is bounded separately from the forced reads. Its two large expression-index checks were inspected after ten minutes: they were executing SQL and consuming CPU/I/O, not blocked on a lock. The first controller was handed off without stopping the PostgreSQL server or its running check containers, extending only the integrity sub-budget inside the original 45-minute task deadline. Starting log lines are not treated as completed relation checks.

## Final release gate status

V12 remains **incomplete**. The completed `pg_amcheck` process exited 2 after approximately 27 minutes, with 859 logged checks and exactly one error: the `source_observation_url` heap-to-index coverage query exceeded its 1,140,000 ms statement timeout. The error was SQLSTATE `57014`, not a newly reported corruption error. Unlike the previous interrupted run, this process drained its work and exited; its error is not hidden or converted into a successful integrity receipt.

The same URL index passed a separate structural check, but that does not replace the missing heap-to-index proof. The successful earlier index rebuild is also not substituted for that acceptance check. No eligibility marker was issued and no schema upgrade was attempted.

| Gate | Actual result |
| --- | --- |
| Regression suite | 76 passed; no skips. |
| Before/after preservation | Passed; schema remains 36, all 133 table counts and private fingerprints match. |
| Stored-value reads | Passed; 130 tables, 458 text/JSON columns. |
| Full relation/heap-to-index run | Incomplete acceptance: finished with one statement timeout. |
| URL index structural check | Passed; insufficient by itself to certify heap coverage. |
| Offline physical checksums | Passed: 2,007 files, 4,838,885 blocks, zero bad checksums. |
| Recoverable baseline artifacts | Separate logical archive fully decoded with `pg_restore --file=/dev/null` and hashed; cluster role definitions also saved privately. A restore into another server was not rehearsed. |
| Actual schema-36 upgrade twice | Not attempted; integrity gate remains closed. |
| Production-copy backfill, PDF/selection/catalog rollback and transaction metrics | Not attempted on this copy; the separate regression suite does not certify these production-shaped gates. |
| Deployment | None. |

The archive and checksum checks were allowed to finish without restarting their underlying work. The private verification controllers were handed off to preserve independent successful results after the index timeout, with the global 45-minute deadline retained. Timings in the sanitized JSON receipt come from Docker's actual start/finish timestamps; intermediate controller timings only measured the continuation interval and must not be read as whole-stage durations.

The isolated PostgreSQL server and task containers were stopped cleanly. The private copy environment was restored byte-for-byte. No existing application or GPU consumer was stopped or reconfigured. Inventory comparison detected only the already-restarting daily backup container's automatic change from restart count 70 to 72; no command was issued to that service. Its restart loop is an unrelated operational issue and was not repaired in this task.

## Bounded continuation

Do not repeat the backup, native-extraction repair or completed regression investigation. The preserved working database remains at schema 36, and the new logical archive is a separate recovery artifact rather than the mutable working directory.

The next run must close the URL index's heap-to-index check with an explicit longer SQL budget, without concurrently running another full export or stored-payload scan. The two expression checks and the export competed for CPU/I/O while repeatedly decoding large retained publication payloads. One observed export progress sample had already streamed 88.9 GB for 3.60 million publication rows; the table's approximately 28.7 GB physical footprint understates the expanded processing work. This is a verification scheduling bottleneck, not evidence that the PDF validator should accept more text.

Use the completed run's exact failed-index evidence and unchanged database identity to qualify a targeted retry; otherwise rerun the complete supported-relation check. Require a successful result, preservation comparison and offline checksum receipt before issuing the copy marker. Reserve time afterward for `validate_page_validation_upgrade.py --expected-schema 36` on pinned commit `16724d0`, using CPU Docling artifacts and the retained original PDF, followed by the existing metrics/audit commands. If the integrity check consumes its budget, stop before the upgrade and keep its result; never change the marker merely to enter the rehearsal.

Private logs, the recovery archive, model copies and controller checkpoints are under `/home/iaia/dentro-validation/v12-resume-20261113T153455Z`. They are not committed. Existing Docling models were copied from a read-only source into this task's own directory; CPU extraction was forced and model downloads disabled. Only the isolated copy's private environment was temporarily extended for this model path, and its exact original bytes have been restored. The sanitized companion JSON records outcomes and source hashes without credentials or document bodies.
