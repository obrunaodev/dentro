# Crawler correction — 2026-11-02

Runtime release: `78bc89e` on the bare metal. The local frontend continues using the same API connection.

## Collection and download identity

The database-owned `it_research.json` dataset now supplies `gazette_queries: ["concurso"]`.
Gazettes use these discovery queries instead of independently searching generic words such as
`edital`, `autoriza`, `retificação` and `homologação`. Those words remain available as publication
vocabulary. IT roles are still evaluated after processing; geography and government branches
continue to come from the account. Saved preferences were compared before and after migration
and were unchanged. The reference manifest and builder preserve the new query policy.

An actual DOU request using the narrower query returned 20 results, with concurso references
in the sampled excerpts. This verifies the request, not complete national coverage.

Downloads now share a normalized URL across sources. First registration is serialized by URL
on PostgreSQL; the URL index supports selection of the canonical resource. Publication origins
remain independent. Attachments derive their source from the original observation and recheck
that publication's authority chain. A shared download cannot transfer another publication's
permissions. Old query contexts remain usable only while the same publisher configuration and
geography are still selected.

Follow-up traversal rejects the observed construction/accountability paths when they have no
explicit concurso reference. This is an additional relevance check, not a claim that every
irrelevant document can be recognized from its URL.

## Existing queue consolidation

`python -m app.download_recovery` reports counts without modifying data. `--apply` requires
download/link workers to be stopped and refuses active link-job leases. Its updates are one
transaction because moved origins and their queued attachments must change together.

The rollout retained all resource rows, files and observations, copied the freshest cached
content to each canonical resource, moved origins and rewrote pending attachments. It cancelled
only duplicate queued fetches and superseded collection queries.

Production receipt:

- 97,340 resource registrations represented 48,958 distinct URLs.
- 58,155 origins moved; 8,079 pending attachment payloads updated.
- 44,753 duplicate fetch jobs cancelled; 44,616 fetch jobs remained queued at consolidation.
- 24 superseded collection jobs cancelled; configured query targets changed from 175 to 161.
- A subsequent database check found **0 URLs with multiple queued/running fetches**.

This removes redundant work; it is not a measurement of doubled end-to-end throughput.

## PDF consumers and recovery

Extraction caches retain their existing JSON format. The reader decodes individual pages
instead of requiring the entire decompressed JSON to fit under the previous 16 MiB limit.
Individual JSON values are bounded to 8 Mi characters, total input to 128 Mi characters and
page count to 20,000. Malformed, duplicated-key and truncated cache structures are rejected.
The existing cache schema checks and accepted-page evidence remain enforced.

The real 75-page cache that previously failed was read in **0.793 seconds**. Five exhausted
classification jobs with this size-limit failure were retried; **all five succeeded**.
Existing model output-limit failures were not reset indiscriminately.

Whitespace-only search passages are omitted while preserving exact source offsets and hashes
for retained passages. The actual HTTP 422 document produced 69 valid passages after this fix.
That document was a construction schedule, so its exhausted indexing job was cancelled with
the explicit reason stored in `worker_jobs.last_error`; its source file was retained.

## Verification and deployment

Isolated container checks, including a separate PostgreSQL test server:

```text
Ran 45 tests in 16.413s
OK

Ran 87 tests in 34.188s
OK

Ran 39 tests in 13.430s
OK
```

The first broad invocation lacked the fixture mount and failed with `FileNotFoundError`.
The corrected invocations above include `/app/tests` and passed. No package was added.

Twenty-one services (24 containers, including four preparation replicas) were updated.
Both GPU extraction workers completed CUDA layout batches after deployment. All 41 protected
containers retained running/stopped state and PID during rollout, including shared projects,
model services, the browser, database and backup service. The isolated test database was
stopped after verification. GPU clocks and host NVIDIA/Docker configuration were unchanged.

The initial concurrent-index attempt timed out behind an existing long coverage transaction
and left an invalid index. After worker shutdown, concurrent reindexing completed and
`pg_index.indisvalid` returned `True`. The schema fingerprint was advanced only after that check.

API health returned `{"status":"ok","storage":"postgresql"}`. The authenticated local catalog
still returned four eligible entries with saved regions configured. Downloads, attachments,
classification and GPU processing were advancing, with no newly exhausted jobs in the sampled
five-minute interval. This release does not certify catalog completeness or resolve all
conflicting-date and model output-limit cases.

Server receipts are under `/home/iaia/dentro-maintenance/crawler-correction` and
`/data/crawler-correction-recovery.json`, with PDF recovery recorded separately in
`/data/crawler-correction-pdf-recovery.json`. The previous release and private environment backup
remain available. Rolling back application code would also require reviewing the queue mappings
and managed query policy; changing only the image tags would not undo consolidation.

The strongest alternative was keeping separate downloads per query and adding workers.
It was rejected because it preserves duplicated work. Raising the whole-cache size limit alone
was also rejected because it leaves decompression and decoding bounded only by total document size.
