# V12 schema-36 upgrade and rollback — 13 November 2026

Started at 13:27:16 BRT (16:27:16 UTC), with a 45-minute deadline at 14:12:16 BRT. Runtime source is pinned to `9033bf7`, including the native-resume fix from `16724d0`. This run uses the existing isolated working database and recovery artifacts; it does not repeat the backup or modify live services, GPU workloads or unrelated drafts.

Status: **V12 passed on the isolated production copy**. All task-owned services stopped by 13:52:58 BRT, within the 45-minute limit. This is a backend/database release gate, not a live deployment.

## Index timeout and integrity scope

The preceding full `pg_amcheck` process drained and exited 2 with exactly one error: SQLSTATE `57014` on the URL expression index's heap-to-index check. Its other checks were not interrupted. The stored run contains 859 unique relation checks. A read-only comparison against the current PostgreSQL catalogs matched all 859 supported relations exactly: 371 heap/TOAST tables and 488 B-tree indexes. The rebuilt index's OID, physical filenode and definition are unchanged, and the saved table/private-data comparison passed before the retry.

The retry target was obtained from the actual timeout diagnostic. It ran alone, without another task-owned database export or full payload scan. SQL timeout was bounded to 29 minutes and the client to 30 minutes, inside the overall task limit. It passed with exit 0 in **980.915 seconds**, using the same `--heapallindexed` check that previously timed out. No validation threshold or index check was weakened; no new rebuild was needed.

The strongest alternative was rerunning the full 859-relation job. It was rejected because the prior job completed with one precisely identified failure, its inventory matches the unchanged copy, and the successful checks can be retained while qualifying the failed check separately. The old log hash, current catalog hash and exact index identity are retained in `relation-scope.json` and the new integrity history.

## Production-copy gates

All stages below completed successfully on the existing copy. The actual rehearsal command was:

```text
python tools/validate_page_validation_upgrade.py --marker /proof/verified-copy.json --output /proof --expected-schema 36 --retained-pdf-dir /task
```

It returned exit 0 with:

```text
V12 immutable decision history verified
V12 isolated production-copy gates passed
```

| Acceptance gate | Actual evidence |
| --- | --- |
| Integrity eligibility | The prior complete 859-relation run plus the successful qualified retry cover the current supported inventory; no unresolved integrity error remains. |
| Physical checksums before upgrade | Exit 0; 2,007 files, 4,838,885 blocks, zero bad checksums. |
| Actual schema migration | Schema **36 to 56**. Both migration executions passed, in 0.271 s and 0.033 s; the second execution was idempotent. The complete schema gate, including baseline reads, took 21.850 s. |
| Existing data and private references | Original account references and baseline counts preserved through migration: 581 workspaces, 28 opportunity records, 344,675 registry sources, 4,314,966 observations and 4,536,389 job records. These are snapshot table counts, not active-concurso or pending-job counts. |
| Interrupted/resumed backfill | The first one-version committed batch exited deliberately with code 23; a second process resumed with two disjoint versions. This tests the durable cursor, not migration of the entire historical cache. |
| Original official PDF | Exact retained SHA-256 `0000f8bc9c6d2c0bf7767c0ca4e77b7d9230dd2ddf7e9489f653f2d72410afd8`, physical page 1. Actual CPU layout/OCR and the restricted trusted validator ran; no Qwen inference. The complete quality gate took 52.831 s. |
| Selection rollback | A deliberately mismatched candidate was refused, and the earlier accepted OCR decision was selected again under a higher generation and publication revision. |
| Immutable history | Five distinct decisions and six events retained; the final selection is generation 6, pointing to the earlier accepted OCR decision. |
| Catalog rollback | A labelled fixture was changed, then restored under a higher revision. A private profile write made after the checkpoint survived. Normal snapshot publication completed at revision 395. |
| Cache/reference preservation | The original extraction-cache fingerprint and original private-reference cohort remained unchanged after the workflow and transaction probes. |
| Transaction/query measurements | Captured on the actual production-shaped copy, not inferred from test fixtures; values below. |
| Final clean shutdown/checksums | Exit 0; 2,190 files, 4,839,154 blocks, zero bad checksums. The copy remains on schema 56 and is stopped cleanly. |

Rollback here means restoring the selected text and the scoped catalog content under new revisions while preserving immutable evidence and later writes. It does **not** mean downgrading the schema or restoring the whole old database over subsequent changes.

## Original-PDF decision trace

| Generation | Candidate | Trusted outcome | Publication revision |
| --- | --- | --- | --- |
| 1 | Retained legacy native text | Rejected: substantial image content | 2 |
| 2 | Fresh native text | Rejected: substantial image content | 4 |
| 3 | Actual CPU Docling output | Unresolved: independent OCR not verified | 6 |
| 4 | CPU OCR | Accepted: automatic quality checks passed | 8 |
| 5 | Controlled mismatched OCR candidate | Unresolved: independent OCR not verified | 10 |
| 6 | Restore generation 4's OCR candidate | Accepted; same retained decision | 12 |

The refused candidates remain in history. This proves the selected sample page's fallback and rollback behavior, not the accuracy of every PDF page in the catalog. The catalog canary is an explicitly labelled verification fixture; its snapshot's 18 records are not a production count or newly discovered concursos.

## Actual timings and regression boundary

The complete production-copy rehearsal took 92.864 s. The separate `--metrics-only` command returned exit 0 with `V12 transaction metrics captured`. Its bounded one-version legacy batch took 23.053 ms. Measured `EXPLAIN (ANALYZE, BUFFERS)` execution times were 0.077 ms for the cache cursor, 5.833 ms for the queue cursor, 0.103 ms for the current validation-job lookup and 0.221 ms for the obsolete-job lookup. These are snapshot measurements with warm caches, not throughput promises.

No application code changed in this task. The preceding 76-test PostgreSQL regression run, including native-resume reuse, changed/missing witness rejection and policy-loss protections, remains the regression evidence for the byte-identical runtime code. It was not rerun or misrepresented as a new test run. This task adds actual schema-36 production-copy integration evidence rather than substituting that earlier test result for the upgrade gate. Publisher crash recovery was not required by this run's receipt; its earlier regression evidence is separate.

## Isolation, preserved services and retained state

All task containers exited 0 and the isolated PostgreSQL server is stopped. The source package and relevant source-file hashes match the pinned local release. No running application or GPU service was stopped or reconfigured; no GPU devices were requested. The only observed original-service state/PID change was the existing daily backup service's automatic restart count increasing from 73 to 75. No command was issued to that service; its restart loop remains outside this task.

The new source/report worktree is `/Users/bruno/projects/dentro-v12-pdf-fallbacks`; other drafts were not edited. The old copy's private environment was not modified in this run. The mutable, upgraded working database remains at `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working`. The separate schema-36 logical archive and private role definitions remain in the preceding task's durable directory and were not deleted or overwritten. No new restore into another server was rehearsed.

The original recovery archive, already fully decoded and hashed, remains separate from the working database. Existing models are mounted read-only for CPU Docling; OCR is CPU-only and Qwen inference is disabled. No packages, images or GPU settings are changed.

Private evidence is under `/home/iaia/dentro-validation/v12-final-20261113T162716Z`; the sanitized companion JSON contains the completed acceptance receipt and code hashes. The backend-only verification adds no browser screen and makes no claim of nationwide concurso coverage or deployment. Live PostgreSQL is neither repaired nor migrated by this test-copy run.
