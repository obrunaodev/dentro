# Gazette CPU retry exhaustion

2026-11-09. Baseline `bd0a57e`; implementation and tests in an isolated worktree. Not deployed.

When a layout or OCR stage reaches its bounded retry limit after a verified physical process exit, the fenced transaction now retains rejected stage evidence with the error, attempt count and exit reason. It then schedules the next stage: layout to OCR, OCR to the existing independently checked vision path. Earlier failed attempts remain retries of the same stage. A worker with no confirmed physical-exit receipt cannot advance, even at its final attempt; this preserves the physical CPU slot and requires supervisor recovery. Existing permission, epoch, resource and lease rechecks still apply.

The rejected evidence records an exhausted extraction attempt, not proof that the page has no text. Recovered pages remain subject to their usual validation and replay gates; this does not implement safe replay of editions with existing acts or change GPU configuration.

Prepared runtime with test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`, SQLite plus isolated PostgreSQL:

```text
Ran 60 tests in 45.517s

OK
```

The regression checks non-final retries, final malformed output through both stages, a final confirmed deadline, and an unconfirmed supervisor on the final attempt. No live services or user data were touched. Alternative: advance on any timeout even without a confirmed physical exit; rejected because that can run two stages concurrently while the earlier process still owns a CPU slot.

## Checkpoint boundary follow-up

A final-attempt error while writing page evidence must not be treated as an extractor failure. The recovery handler now advances only for errors during the controlled stage or batch decoding, before checkpointing begins; later evidence or database errors remain failures. Regression forces an `ExtractionError` at the page checkpoint on the final attempt and verifies that no OCR or synthetic stage evidence is created. The full focused suite was rerun on SQLite and isolated PostgreSQL:

```text
Ran 62 tests in 47.722s

OK
```
