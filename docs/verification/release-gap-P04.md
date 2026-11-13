# P04 — Bounded historical document-reference backfill

Baseline `32573c9`, initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-13 21:58:44 UTC; deadline 22:43:44 UTC. P03 and its reader-fixture follow-up are committed prerequisites; their existing reports were not rewritten. Scope is isolated metadata maintenance and regression tests, with no production backfill or service deployment.

## Implementation

`app.document_reference_backfill.backfill_references(repo, run_id, batch_size=100)` performs one turn. The first call records the highest existing observation ID; later calls retain that ceiling. Each turn selects at most 100 observation IDs in ascending order, after its committed cursor. Gaps are supported. A completed run becomes a no-op; it does not follow newly arriving observations indefinitely.

The existing `ingestion_migrations` and `ingestion_migration_items` tables provide the checkpoint and durable per-observation receipt. Run keys are namespaced as `document-references:<run_id>`, and the checkpoint carries an explicit kind discriminator. Other migration checkpoints/receipts are preserved, and a foreign checkpoint kind is rejected. No new schema version, table or historical migration edit was necessary.

Preparation reads only bounded ID/byte-size metadata first, then one payload at a time. The existing 32-MiB publication metadata limit applies to both an individual payload and the aggregate payload bytes prepared in one turn. Oversized payloads are excluded in SQL rather than read into Python. A further maintenance budget allows at most 100 distinct references per observation; excess document sets are explicitly unresolved, with the retained partial references counted. There is no whole-history or oversized-record memory fallback.

Python parsing and reference preparation take place outside the final write transaction. Commit locks the checkpoint, checks it has not advanced, locks each observation before its source, and verifies the exact prepared payload, run, byte size and source identity. Source sharing permits normal ingestion's reference inserts. Changed evidence or a concurrent winning turn raises `BackfillInputChanged`; no cursor, receipt or partial references from the losing turn commit. The caller can submit another bounded turn; the function does not retry in a tight loop.

References, per-observation receipts and the updated cursor/counters commit together. Existing P03 database guards still enforce exact hash/URL/source identity. Duplicate document entries and preexisting references coalesce. `source_document_versions` is untouched: historical references do not replace its current source/URL version or authorize historical text for publication.

## Malformed records and progress reporting

Receipts identify the observation, owning run/source, metadata byte size and metadata SHA-256 when the bounded payload was available. They store reasons/counts, not another document/text payload. Oversized records deliberately have no invented content hash.

Invalid JSON, invalid document inventories, missing/invalid document identities and reference-budget excess produce durable unresolved outcomes. Valid references in a partly malformed document list can still be retained; the observation remains unresolved. A per-observation savepoint also handles PostgreSQL data exceptions and index resource limits without abandoning later rows. Any new references written for a storage-failing observation are rolled back before its failure receipt is saved. Operational errors such as connection, permission, transaction or storage-availability failures are not converted to successful/unresolved progress: the entire turn fails and its checkpoint does not advance.

The command result reports cumulative `examined`, `referenced` observations, confirmed reference pairs (`references`), `empty`, and `unresolved`, plus the current turn's `processed`, cursor and fixed upper bound. `referenced` and `unresolved` can overlap for partial records. `complete` means the scan reached its ceiling; **`all_migrated` is false whenever unresolved records remain**. These are backend maintenance results and database receipts, with no new browser interface. Engineering can locate an unresolved row from its receipt without rediscovering the source or re-downloading a PDF; automatic reassessment orchestration remains P05 scope.

One explicit CLI invocation performs one turn:

```text
python -m app.document_reference_backfill --run-id <copy-run-id> --batch-size 100
```

It uses the existing `DENTRO_DATABASE_URL`, or the existing `DENTRO_DATA_DIR/development.sqlite3` file. The execution repository opens the existing database without constructor migrations, file creation or startup backfill. Run only against the intended isolated copy for this phase. No production command was executed.

## Acceptance evidence

New SQLite/PostgreSQL cases cover:

- 252 historical observations over three turns, with gaps, boundaries at 100/101, multiple PDFs, duplicate entries and independent sources; a fourth call does no work.
- Reconnection/restart after a committed batch, and a new observation above the fixed ceiling being indexed by P03's normal database trigger while staying outside the old scan's counters.
- Invalid JSON, wrong inventory shapes, partly invalid lists and valid documentless records; later rows still finish and unresolved totals remain visible.
- A payload above 32 MiB and two large bounded payloads that cannot fit one aggregate turn; no unbounded fallback occurs.
- Reference-budget excess, with partial progress explicitly unresolved.
- An injected database failure immediately before checkpoint commit; neither references, receipts nor cursor advance, and retry succeeds on both databases.
- A source observation changing between preparation and commit, and two concurrent turns; stale work cannot authorize the old hash or double-count receipts.
- Invalid batch limits, foreign checkpoint kinds, preservation of unrelated migration state and preservation of the latest-URL ledger.
- Two separate CLI calls with batch size one; each performs exactly one turn without application-schema startup.
- PostgreSQL index-row size failure after an earlier reference insert in the same observation; its partial insert rolls back and the next observation succeeds.
- PostgreSQL JSONB-incompatible legacy data: an escaped NUL in a nonidentity field produces SQLSTATE `22P05`. The added regression first reproduced a whole-turn failure, then passed after data exceptions became durable unresolved receipts. The malformed row does not block its valid neighbor.

Network fetch and PDF extraction boundaries are forbidden in the multi-batch regression. No archived file, OCR engine or model is needed for the maintenance path. Tests use real SQLite/PostgreSQL stores; minimal legacy metadata fixtures install the actual P03 reference schema/guards after historical rows are seeded. They are not a production-copy recovery proof.

Strongest alternative: a dedicated checkpoint table with typed ceiling/counter columns. It would offer stronger schema-level typing, but was rejected because the existing namespaced checkpoint/receipt tables already support this bounded operation without another migration allocation. The tool deliberately stays outside startup. Source-global pauses were also unnecessary for this isolated metadata operation: explicit commit fences detect changed inputs without altering application route ownership.

## Preservation and limits

Only the existing task-owned local CPU client and disposable PostgreSQL container were used. No package/image was added, no GPU or external network route was used, and no live data, iaia service, other application container, source configuration, previous draft or prior receipt was changed. Private logs are under `/Users/bruno/.local/state/dentro/p04-20261113`.

This adds and tests the maintenance tool; it does not claim the production history is indexed. P05's bounded reassessment consumer, live source-cohort proof, production activation and the previously documented unrelated release gaps remain outside this phase.

## Final verification

```text
Ran 142 tests in 146.452s

OK
```

Zero failures, errors or skips. This combines 24 new backfill cases with the 118 P03/reference/reader/progress/publication cases from the previous repair. The final application and test files remained unchanged during this complete run, and their hashes match the companion JSON receipt. Earlier focused runs passed 16 then 19 cases; the additional malformed-Unicode regression first failed with `UntranslatableCharacter`, then passed after its repair. Those intermediate logs are retained rather than presented as the final frozen-source proof.

The task client exited 0 and the disposable database stopped cleanly. Changed Python files parse successfully; `git diff --check` passes. The phase completed within 45 minutes. Only the new maintenance module, its regression module and these new verification receipts are included; existing code, schema declarations, other drafts and running application services were not edited. P04 is implemented/tested locally, not deployed or run on production history. P05 remains unstarted.
