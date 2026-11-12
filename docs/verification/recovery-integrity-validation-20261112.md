# Isolated index rebuild and integrity validation

**The URL index rebuild succeeded. Ordinary full supported structural checks, stored-value reads, preservation checks, and full offline physical checksums passed. The additional heap-to-index coverage check remains incomplete due to its time limit. Production was not repaired or deployed.**

Started 12 November 2026 at 09:00:12 UTC−03:00; deadline 09:45:12 UTC−03:00. Work used `codex/recovery-integrity-validation`, based on `ab2b824`. Only new verification documents were added; previous drafts and application code were unchanged.

## Completed checks

| Check | Observed result |
| --- | --- |
| URL-index rebuild | Passed in 317.502 seconds, within the nine-minute statement limit |
| Index definition and OID | Preserved; physical filenode changed from 212756 to 5659511 |
| Ordinary `pg_amcheck` over the copied database, two workers | Exit 0 in 176.125 seconds; supported heap/TOAST/B-tree checks |
| Forced stored-value reads | 130 tables, 458 text/varchar/JSON/JSONB columns; completed successfully |
| All application-table row counts | 133, identical to the original copied baseline |
| User-linked data fingerprints | 7 groups, all identical |
| Recovered publication 69659 | Still readable; 1,107,474 bytes, unchanged digest |
| Schema | Still 36; no upgrade attempted |
| Clean-shutdown physical checksums | Exit 0 in 141.660 seconds |

The value-read and preservation stage took 315.504 seconds together. Value reads forced heap access and evaluated `md5(column::text)` to force retrieval/decompression rather than merely counting rows. This does not constitute semantic verification of every application value or foreign-key relationship. PostgreSQL's ordinary structural checker supports specific relation/index types; it is not an audit of unsupported access methods.

Offline checksum output:

```text
Checksum operation completed
Files scanned:   2007
Blocks scanned:  4635018
Bad checksums:  0
Data checksum version: 1
```

## Incomplete extended coverage check

The initial `pg_amcheck --heapallindexed --jobs=2 --verbose` invocation was bounded to 840 seconds. It reached the two expensive expression indexes, `source_observation_url` and `source_observation_focus`, which parse stored publication JSON while checking heap-to-index coverage. At the ten-minute checkpoint, their queries had no lock wait; the copied server was using approximately two CPU cores and stayed below its memory limit.

The observer timed out before these checks completed. Its safety cleanup stopped the isolated server, which cancelled the unfinished queries. The resulting administrator-shutdown errors are cancellation evidence, not a new corruption diagnosis. **There is no successful full heap-to-index coverage result.**

The server was then restarted only for independent checks that fit the remaining window. Ordinary structural validation, complete selected stored-value reads, preservation comparisons, and offline checksums all completed successfully. The extended check was not retried indefinitely, and the bounded result was not relabelled as a pass.

## Preserved state and isolation

The immutable forensic snapshot and historical reference remained unchanged. All repair and verification work used the separate working directory `/tmp/dentro-recovery-20261112T020403Z/working`, on its internal Docker network with no published database endpoint or attached application workers. No original observation was replaced by an earlier version, and no rows, profiles, uploads, or preferences were deleted.

The copied database was stopped cleanly after all online checks. Every task verification container finished. The original services retained their recorded states and PIDs; the only observed existing-container change was the already-failing daily backup service restarting itself. No command stopped, restarted, or configured that live service. No GPU, NVIDIA, Docker-daemon, or host-runtime changes were made.

These preservation results compare the repaired snapshot against its recorded baseline. Production continued accepting its own writes; a future live recovery must preserve writes made after the snapshot. This copy must never simply overwrite the current production volume.

## Remaining release gate

Complete heap-to-index coverage for the two expression indexes in a separate bounded run on this already-prepared copy. Allow a larger measured query budget, inspect progress at ten minutes, and stop if the next task's 45-minute deadline would be exceeded. There is no need to recopy the database or rebuild the repaired index again merely to repeat this check.

After that passes, prepare a recoverable duplicate of the repaired schema-36 baseline for V12's 36 → 56 rehearsal. Live database repair, write reconciliation, rollback planning, and deployment remain separate operations. The underlying cause of the original corruption has not been established.

The strongest alternative was treating ordinary structural checks and zero bad page checksums as equivalent to completed heap-to-index coverage. It was rejected because these checks establish different properties; an unfinished coverage check must remain visible.

## Evidence

The sanitized receipt and checksum summary are in `docs/verification/recovery-integrity-20261112/`. Private detailed logs, column-read counts, and preservation fingerprints are retained locally at `/private/tmp/dentro-integrity-proof` and remotely at `/tmp/dentro-recovery-20261112T020403Z/integrity-proof`. Credentials and raw user data are excluded from committed artifacts.
