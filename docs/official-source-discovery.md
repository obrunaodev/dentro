# Official-source discovery

The PostgreSQL registry is the operational source inventory. It stores publisher
identity, government level, power, geography, provenance and reader configuration.
Discovery adds candidates; authority assessment and reader validation are separate.
Neither a reachable URL nor readable navigation proves complete concurso coverage.

Saved account preferences select subscriptions from this shared inventory. Periodic
research queues due discovery and unreadable approved sources without requiring a
manual refresh. A dedicated `research-worker` prevents location selection from
waiting behind model-driven source repairs. Downloads and extracted evidence remain
shared across accounts; account preferences are not changed by discovery.

## Discovery and document handoffs

- Institution readers can start from readable concurso navigation without first
  finding a PDF. Their status is `navigation_validated`, with
  `document_extraction_verified: false`; publication checks still apply afterward.
- Discovery stores pending links, visited URLs and their original website evidence
  in `discovery_targets.result.frontiers`. Bounded runs resume the remaining links
  instead of repeatedly searching only the first pages. Completed walks are
  rediscovered on the configured schedule; failed requests remain retryable.
- Known institution URLs do not require an external directory lookup to start.
  External directories remain optional discovery inputs for unknown institutions.
- Explicit official links establish relationships with gazettes, institutions,
  organizers and individual documents. Banca declarations are associated with the
  particular anchor they precede, not every link in the paragraph.
- PDF addresses embedded in viewer query parameters and HTML resource attributes
  enter normal document discovery. Private destinations and ambiguous viewer
  targets do not acquire authority through unwrapping.

## Browser fallback

Ordinary HTTP remains the default. When a page contains scripts, almost no visible
text and no links, `DENTRO_BROWSER_URL` enables the internal `/render` fallback.
The browser returns rendered HTML; the ordinary authority and relevance rules then
decide which links to collect. It does not submit login forms or infer endpoints.

The optional Compose `browser` profile runs Playwright 1.64.1 with Chromium headless
shell, one session at a time, two CPU cores, 1 GiB RAM, 256 process IDs and a
read-only filesystem. Temporary browser state is confined to tmpfs. There are no
published host ports, database credentials, persistent data mounts or GPU devices.
The subprocess and its browser children are terminated after 55 seconds. Requests
reject non-HTTPS/private DNS destinations, block images/media and external scripts,
and stop accepting resources after 100 requests. This is bounded rendering, not a
general-purpose browser agent or a mechanism for bypassing access restrictions.

The initial isolated CGU measurement found the opening edital and amendments in
3.6 seconds with a 265,252,864-byte peak container memory reading. The image was
1,579,927,363 bytes, about 752 MB above the existing runtime. These measurements
describe one page and do not establish throughput for every publisher.

Build with `deploy/browser-worker.Dockerfile`, set `DENTRO_BROWSER_IMAGE` and
`DENTRO_BROWSER_URL=http://browser-worker:8003`, then enable the `browser` profile.
`tools/benchmark_browser.py` runs inside that image without using PostgreSQL.

## Coverage limits

### Independent discovery and download budgets

With progressive extraction enabled, daily collection reads listing metadata and
queues the observed original resources through `document_links`. A full pending-PDF
budget pauses downloads, not listing enumeration. Low disk space still pauses both
to protect PostgreSQL and the evidence archive. Downloaded HTML receives its own
durable link scan; document attachment rechecks the publication's authority chain.

Discovery request slots are shared by provider hostname in PostgreSQL. The default
Wikidata interval is 60 seconds, with persisted HTTP status, Retry-After and bounded
backoff. Municipal lookups share a cached state/power query for 24 hours and select
only rows with the requested IBGE municipality code. A result at the query limit is
explicitly marked as possibly truncated. A cached response is not proof of coverage.

Known approved sites remain usable during provider cooldowns. Official directories
have their own prioritized queue route, independent from locality requests. The
reference policy includes Paraná's official prefeitura/câmara directory as another
discovery input; its labels must match one unambiguous municipality in that state.
Unmatched entries retain an explicit error. This addition does not map every state.

Official directory links are candidates even when their domains lack a government
suffix. Institution identity and source authority still require validation; social
and private destinations remain excluded. Validator version 6 also accepts HTML's
boolean `download` attribute. Dead validation jobs are retried after a validator
upgrade, then subject to a 24-hour exhausted-job cooldown.

`/api/coverage` reports configured sources with recorded listing checks, actual
periods, failed checks and listing completion separately from PDFs and discovered
sites. It explicitly reports `national_coverage_verified: false`.

Increasing the PDF queue limit was considered and rejected: it would allow more
downloads while leaving discovery coupled to the same backlog and increasing disk
pressure. Independent metadata scheduling fixes that coupling directly.

Verification for these controls: the combined discovery, document pipeline,
scheduler, linked-resource and collector selection reported `Ran 200 tests` / `OK`
against SQLite and an isolated PostgreSQL instance. A final focused PostgreSQL and
discovery selection reported `Ran 49 tests` / `OK`; the metadata-only daily schedule
check reported `Ran 1 test` / `OK`. Frontend output was `tests 46`, `pass 46`,
`fail 0`; production build and TypeScript completed successfully.

### Live verification of discovery controls — 2026-11-01

Runtime `3835d15` is deployed; research and source-agent workers additionally run
`56fe2b8` to apply the same exhausted-validator cooldown through account research.
That correction reported `Ran 10 tests` / `OK`. The API and frontend proxy returned
healthy responses. A live listing run completed with 5,000 pending PDFs, confirming
that download pressure no longer stops metadata checks. The coverage response showed
135 of 138 configured sources with recorded checks at that observation time.

The previously failing Assembleia Legislativa de Mato Grosso page returned 10,785
HTML bytes and three publication links without `AttributeError`. Fifteen dead
validation jobs from the previous validator were requeued with version 6. The three
existing official directory targets completed inventory-version-3 runs. None of the
34 protected container states or process IDs changed during deployment; this
comparison includes Cisca, BH Maps and the shared model services.

External failures remain explicit: Wikidata still returned HTTP 429 with a durable
retry deadline, and the Paraná directory closed the server connection without an
HTTP response. Its job remains retryable; it has not been reported as searched or
complete. The site registry is still not verified nationwide. Private deployment
and container-comparison receipts are under the server's
`/home/iaia/dentro-maintenance/discovery-fixes` directory.

The legacy handoff inspected 25,831 configured pending publication origins, queued
22,354 missing root jobs and 17 link scans through the existing authority rules.
These are publication/job counts, not concurso counts; downloads retain their
normal pressure limit. The receipt is `/data/metadata-download-handoff-recovery.json`.

Deferred root attachment now clears its inline progress marker transactionally,
uses the actual download time to reject stale checkpoint updates, and repeats the
single-concurso HTML admission check before expanding PDF links. New listing checks
also require resources newer than that listing's check instead of reusing an older
24-hour cache entry. Verification reported `Ran 64 tests` / `OK (skipped=9)` and
`Ran 2 tests` / `OK` for the root handoff against isolated PostgreSQL.

The inventory is not a verified mapping of every Brazilian publisher or organizer.
Reader success, discovered publications and complete historical enumeration remain
different measurements. Paginated APIs and forms still require tested declarative
protocol mappings; JavaScript rendering does not automatically solve every search
interface. PCI and AcheConcursos are not runtime dependencies or publication evidence.

The alternative of downloading every gazette before discovering concurso editions
was rejected because it expands unrelated work and misses órgão/banca-only material.
The implemented workflow retains official metadata and observed links first, then
uses the existing download, extraction, validation and catalog queues.

## Rollout verification — 2026-11-01

Runtime `d71a4f9` was deployed on the bare metal. The browser and research services
are running; existing account searches were queued for a refresh without editing
their preferences. The production registry accepted the CGU news page with
`navigation_validated`, validator version 5 and an active reader. The other known
CGU listing was still awaiting its scheduled revalidation at this check.

The live integration test followed the official CGU portal to Cebraspe and found
six opening-notice/amendment resources, including official HTML and PDF versions.
The bounded render took 3.03 seconds and fetched assets only from
`www.cebraspe.org.br` and `apis.cebraspe.org.br`. These were reader tests, not
manually inserted catalog records. Background collection and classification remain
asynchronous. The saved account remains MG-only; no DF/PA/AP preference was added.

Verification output:

- Focused discovery, authority, browser and document tests: `Ran 134 tests` / `OK`.
- Collector suite: `Ran 245 tests` / `OK`, excluding one broken existing fixture.
- That fixture also failed unchanged on the prior revision with
  `AttributeError: 'Response' object has no attribute 'status'`.
- Frontend: `tests 46`, `pass 46`, `fail 0`; production build and TypeScript passed.
- Dedicated research CLI with `--kind research --once`: exit 0.
- Local API: `{"status":"ok","storage":"postgresql"}`; automatic admin login and
  authenticated catalog request succeeded.
- Browser health: `{"status":"ok","concurrency":1,"device":"cpu"}`. Docker
  inspection confirmed user `10001:10001`, read-only storage, 2 CPU cores, 1 GiB,
  no database credentials, no mounted volumes, no published ports and no GPU devices.
- All 29 unrelated containers retained their running/stopped states and process IDs.

Deployment configuration backup, build logs and the container comparison receipt
are under `/home/iaia/dentro-maintenance/source-handoffs-release` on the server.

## Queue and coverage audit — 2026-11-01

Release `601e98a` contains the following verified corrections:

- A reclassification lookup scanned 26,032 unrelated run rows while holding the
  shared write lock. The new expression index changed the measured query from
  `2005.126 ms` to `0.113 ms`. These are lookup timings, not whole-crawler speedups.
- CPU preparation checks the bounded layout queue before claiming input. The
  transactional capacity check remains to prevent concurrent admission races.
- Download workers rotate fetch, attachment and link-scan turns. Storage pressure
  suppresses fetch claims without blocking the other two stages. Recent live
  examples completed in approximately 0.2–0.7 seconds; earlier attachments took
  6–10 seconds. These samples are not a sustained throughput benchmark.
- Links rejected by their current publication authority chain are cancelled with
  the rejection reason instead of repeatedly consuming transient-failure retries.
- Website limits bound each run without discarding later candidates. Unfinished
  roots rotate, and provider roots are refreshed periodically while walks remain
  pending. Failed directory details cannot permanently hide later entries; direct
  external institution links remain unapproved candidates rather than being parsed
  as directory-hosted detail pages. Directory inventory version is now 4.
- Exhausted discovery jobs can re-enter the queue after the policy's failure
  cooldown. Provider cooldowns and HTTP diagnostics remain independently persisted.
- A real OCR job failed with `_csv.Error: field larger than field limit (131072)`.
  Tesseract TSV now treats quotation marks literally. Parser failures become
  recoverable OCR validation errors. The affected page's OCR job subsequently
  succeeded, returning 25,799 characters; numeric consistency still failed, so its
  text was not accepted and visual recovery remained necessary.
- Progressive publication no longer suppresses completed-PDF semantic indexing.
  Four failed search jobs with usable text were retried successfully, and 194
  completed PDFs missing an indexing job were queued. Three older indexing failures
  still had no accepted text and were not presented as indexed documents.

Verification output: `Ran 128 tests` / `OK` across queue, discovery, staged layout,
SQLite and isolated PostgreSQL checks; `Ran 9 tests` / `OK` for OCR and its failure
handoff; `Ran 2 tests` / `OK` for progressive indexing and OCR handoffs. No new
dependencies or frontend changes were required. Production API health returned
`{"status":"ok","storage":"postgresql"}`. Deployment receipts are in
`/home/iaia/dentro-maintenance/crawler-audit`; recovery counters are also stored in
`/data/crawler-audit-recovery.json`.

Increasing worker concurrency was rejected as the primary correction: it would
increase competition for the same database lock, full layout queue and shared GPU
admission. The broad write lock remains an architectural scaling limit, although
its indexed duplicate check now holds it much less time. Replacing it requires
database-enforced duplicate constraints and narrower transaction ownership.

Coverage is still not certified nationwide. At inspection, 3,123 source candidates
were pending authority assessment, and 8,272 municipal/power research targets plus
82 state/power targets remained blocked. These are research targets, not counts of
municipalities or concursos. Wikidata throttling, unavailable portals and incomplete
reader validation still limit the inventory. Both GPUs were processing; layout
examples waited about 100 seconds for shared admission before 1–4 seconds of actual
conversion. Hard OCR/vision pages retain validation requirements and may remain
quarantined. Neither these waits nor running containers prove complete coverage.
