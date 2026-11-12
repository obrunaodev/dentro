# Isolated database recovery investigation — 12 November 2026

**The publication-page recovery is proven on the isolated working copy. Full database recovery remains incomplete because the URL index rebuild reached its five-minute limit. Production was not repaired, migrated, stopped, or reconfigured.**

Started 02:04:03 UTC; hard deadline 02:49:03 UTC. Branch: `codex/database-recovery-investigation`, based on `227aab8`. No application code or previous drafts were changed. No GPU was used.

## Preserved data and isolation

A new full physical snapshot reached 100% with streamed recovery logs. It retained the known source corruption and exited 1 for that checksum failure. The completed manifest was left as `backup_manifest.tmp`; verification used that explicit manifest path and ignored only the manifest file itself. No data-file checksum or WAL-parsing check was disabled.

The verifier returned:

```text
backup successfully verified
```

That establishes faithful transfer and available recovery logs, **not healthy stored data**. PostgreSQL explicitly distinguishes these checks in its [backup-verification documentation](https://www.postgresql.org/docs/16/app-pgverifybackup.html). The complete snapshot was retained unchanged and mounted read-only during investigation. A separate full working copy was made and started on an internal Docker network with no published port or application workers.

The copied server successfully replayed recovery logs and remained at schema 36. We did not import a newer application repository or run schema migration against it.

## Exact damaged-page finding

The failed page is relation `base/16384/16684`, block 376911, physically segment `16684.2`, block 114767. It belongs to the large-value storage for `source_observations`.

Comparison against the retained November 8 copy found:

- Identical page header and change position: `2/9A76AE98`.
- Identical stored checksum: 63070.
- Exactly **one differing bit**, at page byte 1853: damaged value 47, reference value 46.
- PostgreSQL calculated checksum 27028 for the damaged bytes and **63070 for the reference bytes**.

The independent calculations used the already-shipped `pageinspect` extension in a separate local PostgreSQL container, with the exact relation block number. See the [documented checksum and raw-page functions](https://www.postgresql.org/docs/16/pageinspect.html).

The page contains TOAST value 136347, chunks 51–54. The changed byte is inside chunk 54's stored data, not a transaction hint or a page header. The historical parent points to observation **69659**, run **13892**. Reading that same observation in the current working copy failed with SQLSTATE **XX001**, independently confirming its present relevance.

## Working-copy restoration and preservation proof

The working server was stopped cleanly before the file change. The restore script refused an active `postmaster.pid`, aliased source/target files, hash mismatches, differing page headers, or anything other than the independently identified one-bit difference. The target page had to match the preserved snapshot exactly. Only the working file was writable; the source snapshot and historical reference were not modified.

The restored page's SHA-256 is `ae997ec64efc3d07d4d33442ae7324f3265d935d9d04c7b6c9d32475a7737c37`. Its original damaged SHA-256 remains `a8f1b7c6968f527de674f8cf5bda43908cdefcadc438ba4904783043d7e2bdb0` in the preserved snapshot.

After restart, observation 69659 became readable: **1,107,474 bytes**, MD5 `34889b29b70241970564dda0ffa07710`. No observation was replaced with an earlier duplicate. There was no compaction, row deletion, profile replacement, or old-database rollback.

The serial before/after verification passed:

| Check | Result |
| --- | --- |
| Application tables compared | 133 |
| Every application-table row count | Identical |
| Original users | 1 |
| User-linked fingerprint groups | 7, all identical |
| Observation rows | 4,131,257, preserved |
| Worker-job rows | 4,093,876, preserved |
| Affected publication read | XX001 before; readable afterward |

Count queries forced heap scans so the damaged URL index could not influence the count comparison. User-linked rows were hashed, not exported as plaintext. These comparisons cover the copied snapshot; writes made later remain in the untouched live database and must be reconciled before any future cutover.

## Separate index fault and measured limit

URL-index page 7354 has a **valid physical checksum**, 38072. Its posting list is nevertheless logically invalid: `(23403,88)` precedes `(23166,12)` where ordering must increase. This explains why page checksums alone are insufficient.

A normal `REINDEX INDEX public.source_observation_url` was tested on the working copy. It scanned actively rather than remaining stuck. The last saved progress observation was **27,281 of 38,664 heap blocks**. The configured 300-second statement limit cancelled the operation after **300.894 seconds**, SQLSTATE 57014. It was not retried in this window.

The cancelled rebuild did not complete a replacement index. A subsequent targeted `pg_amcheck` still reported the original misplaced posting-list entry. **The working copy is not certified healthy and is not eligible for production cutover or V12.**

The first post-repair read comparison was launched alongside the rebuild and waited behind its lock, reaching its read timeout. The comparison was then rerun serially after REINDEX rolled back; that run completed in 10.548 seconds and produced the preservation results above. An earlier connection attempt also preceded startup readiness and was retried after the copy became ready. Both attempts are retained in private logs.

## Resume the investigation without repeating the large copies

1. Restart only `dentro-recovery-postgres`, on its existing internal network and working directory. Keep the original snapshot read-only. No live project service needs to stop.
2. Repeat the index rebuild once with a longer explicit statement limit, for example nine minutes, within another 45-minute task. Check actual progress before extending any budget. Preserve timeout/failure evidence; do not use an unbounded retry loop.
3. Once it succeeds, run complete supported relation checks including heap-to-index coverage, read retained text values, compare the preservation receipts again, then stop the working server cleanly and run full physical checksums. These broad checks have not been completed here.
4. Only after a clean recovery rehearsal, plan live maintenance separately. Preserve later writes, define rollback and service boundaries, and take a fresh eligible baseline before rerunning V12's 36 → 56 upgrade. No live cutover is authorized by this investigation result.

The strongest alternative was the existing replacement utility, which substitutes an earlier observation with matching source/URL. It was rejected for this case: source and URL equality do not establish byte-for-byte identity of the newer observation. The verified one-bit restoration recovers the existing value while preserving its identity and surrounding data.

## Service boundary and artifacts

The original live database, BH Maps, and Cisca retained their recorded PIDs: 5447, 2565871, and 5441. The only observed existing-container change was the already-failing daily backup service restarting itself. No command changed that service. All eight task-owned remote containers finished or were stopped; the local page-inspection server was also stopped.

The complete snapshot, repaired working copy, and raw evidence are private under `/tmp/dentro-recovery-20261112T020403Z` on the bare metal. Local evidence is under `/private/tmp/dentro-recovery-proof-20261112`. The committed receipt contains aggregate outcomes and hashes, not credentials, raw database pages, publication bodies, or private account rows.

The cause of the bit corruption is **not established**. The available kernel-journal search returned no matching hardware-error entries; that does not establish healthy RAM or storage. Recurrence risk and hardware health require separate investigation before relying on a live recovery.
