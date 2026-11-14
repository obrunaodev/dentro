# P12 — Bounded independent recovery checkpoint

**Incomplete; P13 remains blocked.** Restoration work is stopped, and the new target is preserved. Started 14 November 2026 at 15:52:10 BRT; hard deadline 16:37:10 BRT. Work stopped before the 16:32:10 cleanup boundary. No existing database, archive, application configuration, GPU service or other draft was changed.

## Completed and retained

- Rechecked the actual 15,794,135,206-byte archive and protected globals against P11's recorded SHA-256 manifests. Both passed. Compatible source-package and baseline fingerprints also matched.
- Created only `/home/iaia/dentro-validation/p12-recovery-20261114T182058Z`, with target container `dentro-p12-recovery-20261114-db`, network `none`, no published ports and no restart policy. Original files were mounted read-only.
- Used PostgreSQL image `sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d`, two CPUs/4 GiB RAM, and a one-CPU/768 MiB maintenance client. No GPU or inference was used.
- Initialized the intended UTF8/libc/en_US.utf8 target with page checksums. The new cluster identity is `7708104002410385451`; it intentionally differs from the source cluster. The owner role was recreated with `NOLOGIN` and no original password.
- Restored pre-data atomically in 5.4 seconds.
- Restored and checked exact baseline row counts for **132 of 133 tables**, including **4,536,389 worker jobs**. These remain database rows only; no application worker or scheduler was attached.
- Committed **61 post-data objects**, with a stored catalog fingerprint after each success. Foreign keys and objects belonging to the missing table were not forced into the incomplete target.
- Confirmed that the timed-out observations COPY rolled back to zero rows before restoring independent tables. Previously committed job rows survived restart and rechecking.
- Stopped every task-owned recovery database/client. The PostgreSQL target exited cleanly with code 0. No target data was removed or reinitialized.

The companion JSON contains exact table counts, committed TOC IDs, fingerprints, preserved failures, container states and proof-file hashes. Private helpers, logs and the database are retained on IAIA under the target root; matching helper/log copies are under `/Users/bruno/.local/state/dentro/p12-20261114`.

## What prevented completion

### 1. Timeout implementation differed from the prepared command

This image's `timeout` is BusyBox, which rejected GNU's `--signal`/`--kill-after` flags before `pg_restore` executed. The initial database contained zero restored tables. Portable `timeout -s TERM -k 15 ...` flags passed a compatibility regression and pre-data then restored normally. The failed attempt is preserved; no archive or existing data was altered.

### 2. Observations did not fit the 15-minute object budget

`source_observations` requires **4,314,966 rows**. The COPY remained active, with no reported wait event, and had processed at least **25.4 GB** at its last progress sample. Target PostgreSQL used about one CPU core; the client was lightly loaded. Both source and target reported `pglz` as the default large-text compression method. This evidence shows active expensive processing, not a proven deadlock or corrupt archive. It does not establish an accurate full-duration ETA.

The 900-second guard terminated the client; `pg_restore` handled the signal and returned exit 1 with `pg_restore: terminated by user`. The target stopped cleanly. On restart the table contained zero rows, proving the transaction rollback. The failed COPY was **not retried** in this card. Remaining independent table data was restored instead.

### 3. The persistent maintenance client encountered process exhaustion

After 61 post-data objects, the next command failed with `timeout: fork: Resource temporarily unavailable`, exit 139, consistent with exhaustion of the client's 64-PID allowance. Its full process tree was not captured, so the precise child-process state is not certified. It had not executed the next DDL item, TOC 4305 (`ingestion_hierarchy_grant_checks_pkey`). Before continuation, the target's catalog fingerprint matched the last committed checkpoint.

The persistent-client optimization departed from P11's one-shot command lifecycle. An init-enabled replacement did **not** pass the stress regression of 80 timeout invocations under the same PID limit, so init alone is not a verified fix. The existing 61 objects were preserved, and no host limit/runtime was changed.

Return to **one-shot maintenance clients**, as in P11: one bounded restore command per container, then namespace teardown. Three isolated CLI lifecycle checks passed with portable timeout flags, the same image and PID cap. They ran `true`, not database restoration. Actual post-data continuation using that correction is still unverified and must be checked at the next restore turn. Do not simply raise the PID limit or keep reusing the problematic persistent client.

## Explicitly unfinished

1. Restore the observations table in a newly authorized, larger single-object time window. Fifteen minutes was insufficient; no longer-run ETA is claimed.
2. Restore the five archived sequence values and verify `last_value`/`is_called`.
3. Complete post-data, including deferred foreign keys and objects belonging to observations. Skip only already committed, definition-verified TOC items.
4. Recheck all 133 counts, ownership/ACLs, constraints/index validity, seven private fingerprint groups and the original observation witness.
5. Verify the referenced PDF through restored provenance and its read-only archive bytes; run compatible application getters with extraction and schema writes forbidden.

Private/application verification was **not completed**. The initial private-query attempt encountered the already stopped target, and later helper checks did not reach that stage. No private-value output, successful application smoke, full database recovery, schema upgrade or release approval is claimed. The data target is still the schema-36 recovery attempt; no application constructor migration was invoked.

## Safe continuation handoff

Use the existing target and immutable archive, not another full restore. The checkpoint is:

`/home/iaia/dentro-validation/p12-recovery-20261114T182058Z/proof/checkpoint.json`

Before restarting work, inspect the source archive binding, exact image ID, target labels, isolated mounts/network, new cluster identity and latest catalog fingerprint. Confirm all target containers are stopped and the observations table remains empty. Recheck committed table counts as needed; a different count/fingerprint stops recovery rather than authorizing an append or overwrite.

The saved controller's absolute deadline is expired after this session. Its `main`, `resume-empty` and one-shot continuation entry points are deliberately guarded; **do not invoke them as a generic resume command** or rerun pre-data. Prepare a checkpoint-aware controller with a new authorized deadline and one-shot client lifecycles. Preserve the old helpers/logs for diagnosis.

The bound data allow-list for observations is `proof/lists/4593`, derived from this archive's TOC. It is an artifact-specific identity, not a universal table mapping. Use only that pending table's transactional COPY, with a larger object budget inside the new session budget. Do not re-copy the other 132 tables. If it again cannot finish, stop rather than loop through the same restore indefinitely.

After table data is complete, finish sequences and missing post-data in dependency order. Reconcile the saved 61 TOC IDs against current definitions and the catalog fingerprint before skipping them. Do not bypass constraints, truncate tables, downgrade the archive, replace original observations, migrate a live database or start restored jobs to make the gate pass.

Maintenance client exit 137 on cleanup reflects termination of its idle process; it is not the database's exit status. The database itself stopped cleanly. The retained data/proof directory and original archives must remain intact; no destructive cleanup is authorized here.

## Scope and decision

The source archive and every pre-existing database/copy were preserved. Container inventory comparisons found no external configuration changes. They did observe restart-count/PID changes in 24 existing worker/service containers, retained individually in the receipt. No command targeted those services; their restart causes were not established within this card and must not be represented as verified normal behaviour. No application code, package, GPU/runtime configuration or deployment changed.

Strongest alternative: retry the complete archive with higher resource/process limits. Rejected because it would discard useful checkpoints, hide the helper lifecycle failure and exceed the agreed bounds. The retained 132-table/61-object checkpoint allows only missing work to resume while keeping full recovery explicitly unapproved.
