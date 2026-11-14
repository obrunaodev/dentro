# P12 — Resumed recovery and client-process correction

**Incomplete; P13 remains blocked. Deployment: no.** This continuation began on 14 November 2026 at 16:48:13 BRT, with a 17:33:13 hard deadline. Recovery work and cleanup finished at 17:26:49 BRT, inside the 45-minute limit. The prior checkpoint and reports remain unchanged. Baseline commit: `d84068b`.

## Verified progress

| Gate | Before this continuation | Preserved result |
| --- | --- | --- |
| Table data | 132/133 tables | 132/133; every saved table count rechecked |
| Post-data objects | 61/281 | **179/281**, including 118 new committed objects |
| Observations | Missing | Still missing; timed-out COPY rolled back to zero rows |
| Sequence values | 0/5 verified | Still pending |
| Private fingerprints, original-PDF/application reads | Pending | Still pending |

The target is the existing isolated database, not a replacement or a fresh full restore:

`/home/iaia/dentro-validation/p12-recovery-20261114T182058Z`

The saved state is `proof/checkpoint.json`. Its latest catalog fingerprint is `62df0f474253929c53b81cbfad9365cc`; cluster identity remains `7708104002410385451`. The companion JSON records every committed TOC ID, count, timing, proof hash and final container state.

## Client-process issue: correction verified

The persistent maintenance container previously exhausted its 64-PID allowance. This continuation used one new `docker run --rm` client per bounded restore command. Each command retained the same 64-PID limit, one CPU and 768 MiB memory cap; the database retained two CPUs and 4 GiB. Timeout uses the image's supported BusyBox syntax: `timeout -s TERM -k 15`.

The first **65 actual successful post-data restores** crossed the earlier failure threshold. After each command, the client container's absence was checked. Another 53 independent restores succeeded after the observations attempt. No persistent-client reuse, PID-limit increase, package/image installation or Docker/NVIDIA maintenance was needed.

Verbatim regression event:

```text
{"stage": "client_process_regression_passed", "actual_restores": 65}
```

These are executed restore/lifecycle checks, not a new application unit-test run. Application code was unchanged. Private controller files and their hashes are retained; the PostgreSQL regression exercised real DDL rather than mocked SQL or `true` commands.

## Observations: one larger attempt, no retry loop

Exactly one observations COPY ran in this continuation, with a **1,800-second window**. It reused this archive's exact TABLE DATA allow-list, `proof/lists/4593`, with `--single-transaction --exit-on-error`. Previously restored table data was not recopied.

The last captured sample, at approximately 1,780 seconds, reported **58,509,541,309 bytes and 1,951,455 rows processed**. These were uncommitted progress counters, not recovered rows. The required final count is 4,314,966.

The command reached its limit and returned exit 1. Its saved error is:

```text
pg_restore: terminated by user
```

After clean shutdown and restart of this target only, `SELECT count(*) FROM source_observations` returned zero. The catalog fingerprint matched its last committed value. Representative preserved counts were rechecked: 4,536,389 worker jobs and 376,370 source runs. No application worker was attached, and restored jobs remain inert rows.

No second COPY was launched. Remaining time was used for constraints/indexes belonging to already restored tables. Index ownership was read from the bound archive's SQL; objects belonging to missing table data and foreign-key completion were deferred. Each successful DDL item committed atomically and updated the fingerprint. The continuation stopped before beginning another item near its cutoff; no independent-stage failure occurred.

Verbatim final event:

```text
{"stage": "stopped", "complete": false, "tables": 132, "postdata": 179}
```

## What this establishes, and what it does not

The client lifecycle correction works across the demonstrated workload. The large table does not fit a 30-minute COPY at the retained resource settings. It continued advancing; samples included active execution, file-extension waits and a WAL-write wait. Those samples do **not** establish a complete bottleneck diagnosis, a full-duration ETA, corrupt archive data or a deadlock.

Do not schedule a third identical COPY automatically. Before another large attempt, measure the restore bottleneck on a small isolated sample. The existing PostgreSQL build reports `--with-lz4`, making session-scoped lossless compression a candidate for measurement without adding a package. No LZ4 benchmark, configuration change or speed improvement is claimed here. Any storage-setting experiment must preserve the archive, logical row/private hashes and previously committed target objects; it is not permission to modify live PostgreSQL.

Still required for P12: restore observations successfully; restore/verify the five sequence values; complete the remaining **102 post-data objects**; verify the full counts, owners/ACLs, indexes and constraints; match seven private fingerprint groups and the observation witness; and verify original PDF bytes plus compatible read-only application calls. Full recovery and schema upgrade are separate gates. None of the pending gates is approved by this partial checkpoint.

## Preserved environment and evidence

- All task-owned recovery containers are stopped; PostgreSQL exited **0**. One-shot clients were removed. The two old stopped clients retain their earlier exit codes and were not reused.
- Original archives, prior copies and completed database work remain intact. The source archive still has 15,794,135,206 bytes and the recorded modification time. The prior successful full-checksum receipt was reused explicitly; this turn did not rehash the entire archive.
- No application, GPU, host runtime, other draft, live database or external-service configuration was changed. No command restarted an external service.
- The complete-turn inventory comparison found one external runtime change: `/dentro-database-backup-1` changed PID and restart count from 15 to 16, while its configuration hash matched. This is the previously recorded backup restart issue; this turn did not investigate its cause. All other inventoried external state/configuration hashes matched.
- New private helpers/logs: local `/Users/bruno/.local/state/dentro/p12-resume-20261114T194813Z`; remote `resume_recovery_194813.py`, `finish_independent_194813.py`, and proof subdirectories `continuation-20261114T194813Z` / `continuation-independent-20261114T194813Z` under the target root.

Both controllers have expired absolute deadlines and one-use evidence directories. **Do not rerun them as generic resume commands.** A later continuation must bind the archive/image/cluster, check the current catalog fingerprint and data state, skip all 179 committed TOC objects, preserve failed-attempt logs and use a newly bounded controller. No destructive cleanup is authorized.

Strongest alternative: keep the persistent client and raise its PID allowance, then repeat the full restore. Rejected because it conceals the lifecycle problem and repeats completed work. One-shot clients solved the demonstrated process issue while preserving independent progress; the COPY-time problem remains explicit.
