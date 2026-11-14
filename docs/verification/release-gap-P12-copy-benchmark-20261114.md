# P12 — Observations COPY investigation and restore benchmark

**Investigation verified; P12 recovery remains incomplete. No deployment or full COPY retry.** Started 14 November 2026 at 17:29:42 BRT; hard deadline 18:14:42 BRT. Baseline commit: `6d60c39`. Timed comparisons, original-stream audit and cleanup completed before this report. Existing recovery work and other drafts were preserved.

## Why the COPY is expensive

1. **This table expands to about 100 GB of SQL/text.** The selected original archive item decoded successfully into **100,213,106,653 bytes and 4,315,000 SQL lines**, including its small header/trailer. The immutable baseline expects 4,314,966 observations. The 15,794,135,206-byte backup is a compressed archive containing every table; its file size is not the volume PostgreSQL must process for this one COPY.
2. **Long text is recompressed during insertion.** The archive supplies ordinary text, not reusable physical database pages. PostgreSQL's default `pglz` large-value compression consumed a median **10.54 database CPU seconds** for the real 513 MiB sample. Switching only text compression to LZ4 reduced that to **3.25 seconds**, approximately **69% less CPU**. Storage/WAL volume fell only about 3%, supporting compression work as a demonstrated cost rather than explaining the gain solely through fewer written bytes.
3. **Shared-host waits make elapsed time variable.** The same native LZ4 operation ranged from 3.56 to 23.77 seconds across the two comparison groups. Host CPU/I/O pressure was observed. The evidence does not attribute individual delays to a particular external service, a hardware defect or a precise scheduling mechanism.

PostgreSQL documents that large values are compressed/chunked and that columns without an explicit compression setting consult `default_toast_compression` when inserting data. This is a storage implementation choice, not permission to change extracted content or validation authority. [PostgreSQL 16 TOAST documentation](https://www.postgresql.org/docs/16/storage-toast.html).

The full-stream audit took **600.66 seconds**, including container startup, decoding, pipe transfer and byte/line counting. It initially used one CPU; after identifying substantial counter CPU use, only that disposable utility was raised to two CPUs. It retained a 256 MiB RAM limit and an 80 MiB/s source-read cap. **Do not call this pure decompression timing or compare it as a one-CPU COPY benchmark.** No text stream was stored in PostgreSQL or as a 100 GB plaintext file. The selected stream completed with exit 0 and no stderr; this is not a completed database restore or a full-table content fingerprint.

## Controlled sample and results

The sample is an immutable prefix of the original observations TABLE DATA item, not synthetic text: **8,056 rows / 537,899,792 bytes (512.98 MiB)**. Median row length is 1,698 bytes, p95 419,520 bytes and maximum 8,592,574 bytes. That skew is another reason not to estimate time solely from rows processed.

Every comparison used the existing PostgreSQL 16.14 image, a new network-isolated database capped at **two CPUs / 4 GiB**, and one CPU / 768 MiB for the restore client. `fsync`, `full_page_writes` and `synchronous_commit` remained on. No packages, GPUs, driver/runtime changes or application services were involved. Fresh sample tables/databases were used; case order rotated. Old benchmark rows were retained rather than truncated or dropped.

### Nine raw COPY comparisons: isolate compression cost

Median of three runs per case; loading/commit timed separately from content verification:

| Text compression / WAL compression | Load seconds | Database CPU seconds | Stored bytes | WAL bytes |
| --- | ---: | ---: | ---: | ---: |
| pglz / pglz | 15.04 | 10.54 | 198,533,120 | 202,635,312 |
| LZ4 / pglz | **3.34** | **3.25** | **192,643,072** | **196,520,296** |
| LZ4 / LZ4 | 8.12 | 3.36 | 192,643,072 | 196,520,720 |

The raw-load wall-time improvement was 4.50× in this sample. It is **not** a measured whole-archive restore improvement. Changing WAL compression added no consistent benefit, so it is not recommended. Normal durability settings were retained; WAL compression is distinct from disabling durability. [PostgreSQL 16 WAL settings](https://www.postgresql.org/docs/16/runtime-config-wal.html).

### Six actual native pg_restore comparisons

A gzip-level-6 custom archive was generated from the verified sample table. Its identity is recorded in the JSON receipt; it is **not** a replacement for the original recovery archive. Both methods restored the same archive item into fresh existing empty tables using `--single-transaction --exit-on-error` and the same CPU limits.

| Native restore setting | Seconds across three runs | Median |
| --- | --- | ---: |
| Original pglz text compression | 13.83 / 20.39 / 16.97 | **16.97 s** |
| Session-scoped LZ4 text compression | 13.74 / 18.55 / 7.22 | **13.74 s** |

The actual command's median improvement was **1.24×, or about 19% less elapsed time**. Do not substitute the raw COPY's 4.50× result for this result. Standalone sample-archive decoding to `/dev/null` took 1.78 seconds, including utility startup; that smaller sample does not establish full-table decompression duration.

### Six buffered-pipeline comparisons and a rollback test

An additional interleaved comparison held text compression at LZ4 and compared native `pg_restore` with a `pg_restore → psql` stream. The producer emitted `COMMIT` only after successful archive output; failure emitted rollback rather than allowing EOF to commit partial data. This kept bounded pipe buffers and the same aggregate one-CPU client cap.

- Native LZ4 control: 3.56 / 7.05 / 23.77 seconds; median **7.05**.
- Buffered LZ4 stream: 8.71 / 4.21 / 5.41 seconds; median **5.41**.
- Deliberate producer failure after COPY but before commit: **exit 7, zero committed rows**.

The pipeline passed its transaction/content checks, but the overlapping timing ranges do not establish a reliable extra benefit worth replacing the native recovery command. Its lower median is reported, not promoted into a guaranteed speedup. No custom stream path was installed into Dentro.

## Content verification and retained failures

All **21 timed comparison cases** matched the same order-independent content fingerprint for all three original columns and all 8,056 observations:

`7dc75afcea0ef5b29a7d46972228188d48b1dbea47d51ca61837316703d6fdef`

The source COPY bytes retain SHA-256 `834d2036513e1f539c75d7645e1af24bd2a5c94c13a1d50eaa70239b863a5f98`. Canonical verification hashes each complete encoded row with its original ID/run ID, sorts those identities and checks duplicates; it does not assume a table scan returns insertion order. Chunk-boundary/order independence and changed-content detection were exercised before the comparison rerun. Native LZ4 restores actually reported LZ4 compression on 2,918 larger values; the 5,138 smaller values remained uncompressed, as expected.

Initial helper failures remain in the private evidence: prefix extraction stopped with an unclosed-output-pipe cleanup problem; a new bind directory was initially absent; and an order-sensitive fingerprint rejected the first LZ4 table. The saved prefix was reused. A full join by ID subsequently found **zero missing rows and zero differing run IDs/payloads**, proving the last failure was verification ordering rather than changed values. Those failed attempts are not counted among the 21 successful comparison cases. No failure was repaired by weakening content comparison.

A task-owned SSH client also remained waiting after its remote process had finished. Keepalives were disabled. That specific client was closed after checking saved results and remote/container completion; its network cause was not established. Future task commands can use per-command keepalives without editing shared SSH settings. It is a monitoring issue, separate from measured database compression cost.

## Recommended recovery method and gates

**Keep native transactional pg_restore and set `PGOPTIONS=-c default_toast_compression=lz4` for its one-shot maintenance client.** The existing image already supports LZ4. The native benchmark verified the setting on restored values; it does not require another package, a shared PostgreSQL configuration change, a custom extraction pipeline or GPU access.

Before the next actual recovery attempt:

1. Rebind the existing recovery container/image, archive, cluster identity and saved catalog fingerprint. Preserve all **132 restored tables and 179 committed post-data objects**. Do not replay the whole archive or re-copy completed tables.
2. Inspect the actual missing table's `attcompression` and storage metadata after authorized target startup. The archived table definition has plain `payload text`; session defaults apply when no explicit column compression overrides them. If current metadata differs, stop and explain the mismatch rather than silently alter the target schema.
3. Use only the original bound observations TABLE DATA item (`proof/lists/4593` for this immutable archive), existing transaction/error flags and a new bounded controller. Verify the effective setting through the real client connection. Keep normal durability, resource limits and source read-only mounts.
4. Size the object window using the **100.2 GB decoded workload**, observed end-to-end variability and remaining cleanup time. The benchmark does not prove that the full COPY will finish within another 30-minute window. If the budget cannot accommodate it, do not launch another identical guaranteed-timeout attempt; obtain a properly bounded longer object window or separately specify/test chunk checkpoint semantics before changing the verified P11 procedure.
5. After successful COPY, verify the full 4,314,966-row count and existing witness/private-state gates, then restore sequences and remaining post-data. A faster compression setting does not waive any P12 acceptance gate.

The custom buffered transaction path was the strongest alternative tested. Rejected for the next attempt because its small-sample gain was noisy and it adds a new commit/error boundary to maintain. Disabling fsync, using unlogged recovery data, raising shared GPU/CPU clocks or rewriting/dropping historical observations was not needed or performed.

## Preserved state and reproducibility

- Recovery stayed stopped throughout. Its checkpoint SHA-256 is unchanged: `18c4df8e700c9074776a7c309f40661f5e6f68daf4f278557e815d777d040444`; catalog fingerprint remains `62df0f474253929c53b81cbfad9365cc`. P12/P13 remain blocked on full recovery acceptance.
- The new benchmark database is stopped, exit **0**. All task utility containers were removed. Private sample/archive, tables, scripts and failure logs are retained under `/home/iaia/dentro-validation/p12-copy-benchmark-20261114T202942Z`; local copies/receipt are under `/Users/bruno/.local/state/dentro/p12-bench-20261114T202942Z`.
- No existing service configuration changed. `/dentro-database-backup-1` changed PID/restart count from 16 to 18, with the same configuration hash. No command targeted it; its previously recorded restart issue was not investigated here. Other inventoried external state/configuration hashes matched.
- Original archive size/mtime matched before and after; original files were mounted read-only. No live database, application, crawler, GPU service, schema migration or other draft was edited. This card ran manual PostgreSQL/CLI benchmarks and receipt checks, not an application test-suite rerun.
- The companion JSON preserves all runs, settings, hashes, counters, rollback proof, setup failures and inventory differences. Controllers have absolute deadlines; do not rerun them unchanged as generic resume commands. No destructive cleanup was authorized.
