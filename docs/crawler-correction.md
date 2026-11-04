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

## Processing dependency recovery — 2026-11-03

Worker release `42daa41` includes `53f0f85` (durable failure recovery) and
`42daa41` (reactivating eligible workspaces). Twenty services, comprising 23
running containers, were updated on the bare metal. The API, model, inference
gateway, database and shared projects retained their existing containers.

Only queued/running layout jobs consume runnable capacity. Exhausted spool files
remain on disk and still count toward the actual free-space reserve. A failed
file therefore cannot permanently occupy a queue slot, while disk protection
continues to apply.

Normal exhaustion and final lease expiry commit a `processing_recovery` job in
the same transaction as the dead job state. The stage-validation worker consumes
these recovery jobs. The scheduler also supplies bounded recovery tasks for
legacy failures. No schema migration or package installation is needed.

Recovery checks current ownership, document completion and page checkpoints.
Already committed work receives a durable continuation when needed. An unresolved
exhausted dependency becomes `quarantined` in `extraction_documents`; processing
validation retains the failure's job ID and reason. Failed initial inspections
also receive a `workspace_triage` record with `recovery_needed`. Existing browser
cards display **Recuperação necessária**. Recovery jobs and diagnostics use the
existing administrator API; no new administration screen was added. The original
jobs retain their retry counts and errors. Explicit retries remain available;
successful retried inspections restore processing admission.

Quarantined documents release concurso processing sessions. An excluded workspace
can also return to the queue when the current catalog establishes eligibility,
such as reopened inscrições. Missing or uncertain dates cannot reactivate it, and
redirected duplicate workspaces retain their identity.

Final built-image verification, including isolated PostgreSQL:

```text
Ran 65 tests in 33.517s

OK
```

Additional SQLite recovery/queue/workspace checks reported `Ran 61 tests` / `OK`;
the subsequent reopening checks reported `Ran 28 tests` / `OK`. A broader
bare-metal selection reported `Ran 98 tests`, with 30 skips and 17 setup errors.
All 17 errors were `RegistryNotInitialized` in the unchanged scheduler fixture;
the unchanged baseline independently reported `Ran 17 tests` /
`FAILED (errors=17)`. Those fixture defects were left outside this fix.

Production recovery completed **30 tasks**, with zero exhausted recovery tasks.
Fourteen stalled files moved to quarantine: eleven initial inspections and three
extraction dependencies. This records unresolved files accurately; it does not
claim their content was extracted. All 25 original files checked against the
pre-deployment affected-document inventory remained present. Layout processing
then completed a batch in 98.477 seconds and its continuation in 0.369 seconds.
These are observed job durations, not a throughput estimate.

All 57 protected pre-existing containers retained configuration, running/stopped
state and PID. Selected worker environment values and resource settings were
preserved; environment ordering and empty/null DNS-list serialization were
normalized during comparison. GPU clocks remained 1200/5001 MHz and power limits
370/350 W. The API returned `{"status":"ok","storage":"postgresql"}`, and the
saved account preference hash remained unchanged.

Private inventory, configuration backup, image rollback override, test logs and
verification receipts are in
`/home/iaia/dentro-maintenance/processing-blockages`. Affected document/job state
snapshots are under `/data/maintenance/processing-blockages` in application
storage. Existing images remain available. Application rollback must preserve
newly committed page evidence; it must not restore the old database snapshot over
work completed since deployment. The isolated test database was stopped.

Increasing queue limits or worker counts was considered and rejected because
neither reconciles an exhausted dependency with the document/session waiting on
it. Source discovery fixes and extraction model changes are separate work.

### Discovery and PDF verification correction — 2026-11-03

Worker release `85b22f5` is deployed. Discovery now matches institution labels
without accents and continues researching due locations that already have a
known gazette. Discovery version 2 restarts saved website roots once while
preserving provider cooldowns; institution inventory version 5 refreshes its
directory scans. A known gazette still does not mean complete institutional
coverage.

HTTP collection rejects unsolicited partial responses, mismatched content
lengths and raw PDFs without a trailing EOF marker. Invalid old PDF cache entries
are fetched again. Secondary PDF-parser failures now reject that extraction
candidate and allow the existing fallback stages to run.

Vision verification version 2 can independently corroborate numbers missing from
full-page OCR using bounded, 600-dpi word crops. Native PDF text, Poppler geometry
and crop OCR must agree; the original confidence threshold remains unchanged.
Real saved-output replay rejected both incorrect model transcriptions and
accepted the correct transcription. This did not deploy Strata or change model
weights. Three complete legacy PDFs also passed first-page extraction checks;
this is not verification of every page in those files.

The final broad suite passed 223 tests and reported three pre-existing
`RegistryNotInitialized` fixture errors, independently reproduced on release
`42daa41`. The transport/CMS suite reported `Ran 19 tests` / `OK`.

Eleven truncated files were queued for replacement through normal download jobs;
none had completed replacement at the last observation. Storage pressure was
not blocking them: 306 pending contest documents against a 5,000-document limit.
The download queue contained 457 contest downloads and was completing older jobs.
Three complete legacy files outside active workspaces remain retained without
new deep-processing jobs. One production vision page passed version 2 and
another remained rejected. Discovery version 2 had completed 32 target updates.
These observations do not certify nationwide coverage or completed repair work.

All 23 updated worker containers were running. All 76 protected containers kept
their prior configuration, PID and running/stopped state; saved user preferences
were unchanged. API, inference and model services were not upgraded. BH Maps
remained stopped. Maintenance receipts, rollback image settings and test logs are
under `/home/iaia/dentro-maintenance/discovery-verification-fixes`; the durable
repair receipt is `/data/maintenance/discovery-verification-fixes/recovery.json`.

Lowering verification thresholds or increasing queue limits was rejected because
neither establishes that extracted numbers are correct or fixes incomplete HTTP
responses.

### Attachment backlog and navigation correction — 2026-11-03

Release `33be54f` is deployed to the 23 processing worker containers. The audit
found that attachment identity included the fetch timestamp: rechecking unchanged
bytes generated another attachment for every known publication origin. The queue
contained 567,899 pending attachment jobs immediately before consolidation.

Attachment keys now include archived content identity. Unchanged content does
not recreate completed attachments; changed content, including a publisher
reverting to previously seen bytes, still schedules an update. Distinct sources,
publication origins and live leases remain independent.

Document extraction also admitted global navigation whenever its label contained
“concurso.” HTML and embedded HTML readers now omit global menu links. Existing
queued work checks immutable archived HTML and rejects a target only when it
appears in navigation and nowhere in the document body. Missing archives do not
establish that a link is unrelated. This is a backend worker correction, with no
new browser control.

Maintenance cancelled **480,764 duplicate attachment jobs**, retaining one queued
job per publication origin/resource and leaving **87,135** pending attachments.
No source records or files were deleted. Counts before and after remained
104,258 linked resources, 192,550 publication origins and 1,821,935 observations.
The prior queued states are saved in application storage at
`/data/maintenance/attachment-backlog/queued-attachments.jsonl.gz`, SHA-256
`94430d405e81a8456ab0aa9148a691d5e61083ab1ae7d0b903ffbf0092998289`.
Cancelled duplicates remain in `worker_jobs` with the reason identifying their
replacement; they are not failures awaiting another retry.

Verification reported `Ran 84 tests in 22.428s` / `OK`, including PostgreSQL,
SQLite, changed-byte/reversion, archived navigation and worker cancellation tests.
The API returned `{"status":"ok","storage":"postgresql"}`. All 76 protected
containers retained their configuration, PID and running/stopped state, and
saved user preferences were unchanged. Release, inventory, image rollback and
recovery receipts are under
`/home/iaia/dentro-maintenance/attachment-backlog`.

After restart, five contest downloads and nine attachments completed, and two
navigation-only attachments were cancelled. Eleven earlier damaged-PDF repair
downloads remained queued. A follow-up audit found 113 overlapping queued
attachments during migration; sampled pairs were one retained legacy timestamp
key and one new content key. These transitional overlaps are not counted as
completed work or evidence of zero remaining duplication. Genuine pending work
continues to drain, and complete concurso coverage remains unverified.

Adding more workers was the strongest alternative, but was rejected as the first
fix because it would spend more resources executing the same repeated jobs and
following the same unrelated navigation.
