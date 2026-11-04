# Concurso ingestion v2 — acceptance tests

Status: **test specification, not executable tests or passing results**. These tests define acceptance of the [design](concurso-ingestion-v2.md). The [release plan](concurso-ingestion-v2-rollout.md) assigns the gates. Every ID must be mapped to executable test names and observed results in the implementation release receipt.

## 1. Test harness and evidence

Use the existing `unittest` suites in `backend/tests` and `tests`, existing fixture directories under those trees, and Node tests in `frontend/test`. Mock transport, clocks and external process boundaries when appropriate; run real parsers, identity logic, persistence and projection. Do not mock internal modules merely to assert they were called.

Each fixture bundle must contain a frozen clock/timezone, request and final URLs, HTTP status/content type, response bytes/digest, source/reader/authority revisions, record locators, expected relationships and expected inclusion/exclusion reasons. Mark fixtures synthetic or captured. Synthetic fixture domains must be portable; rerun a representative end-to-end bundle with renamed hosts, institutions, states and notice identifiers to catch hardcoded behavior.

Use captured or existing valid PDF fixtures to exercise native extraction. Add tiny controlled PDFs for role annexes, multiple acts and scanned/table pages if existing fixtures cannot express the case, using already available tools. Do not introduce a package without approval. Model-dependent tests use controlled responses at the model I/O boundary and prove validation of those responses, not model intelligence. Run at least one actual CPU PDF/layout/OCR smoke case in the existing image.

Concurrency tests marked **PG** require real PostgreSQL with independent connections and barriers controlling interleaving. SQLite success does not substitute for these tests. Use a separate test database through `DENTRO_TEST_DATABASE_URL`; never production. Tests marked **UI** must assert browser-visible state through the existing UI test approach and an actual browser smoke run; API shape checks alone are insufficient.

## 2. Source discovery and enumeration

| ID | Given / when | Required result |
| --- | --- | --- |
| SRC-01 | New account supplies only levels, powers and geographic IDs; save, reload, then run discovery | Choices persist; automatic registry resolution and server-owned IT vocabulary run without user URLs/keywords. A second identical account shares equivalent public work. A different scope does not share its pagination checkpoint. |
| SRC-02 | Fourth state/city; invalid-only municipal judiciary; mixed federal/municipal and executive/judiciary selections; verified DF institution; federal workplace different from headquarters | Limits and invalid-only requests receive clear errors. Mixed valid selections persist, yielding federal judiciary and municipal executive but no municipal judiciary target. DF uses evidenced jurisdiction. Federal matching uses workplace; unknown authorization workplace stays labeled. |
| SRC-03 | Official directory contains a previously unknown institution, subordinate entity, footer link, ambiguous municipal identity and failed row | Valid identities receive separate records and provenance; footer is not approved; ambiguous/failed rows remain explicit gaps; later rows proceed. Repeat with renamed fixture identities and hosts with the same result. |
| SRC-04 | Verified directory → institution → publication evidence with a working reader; model unavailable | Deterministic approval and collection proceed. Removing an authority edge, changing scope, or supplying only a government-looking hostname leaves the source pending. A model's positive answer cannot replace missing evidence. Rejected unchanged evidence is not reapproved. |
| SRC-05 | Approved `/orgao-a` namespace, sibling `/orgao-b`, prefix collision `/orgao-ab`, shared platform query `entity=A`, and an exact CDN PDF | Only authorized path segments/query scope and the exact CDN file are fetched. No sibling site, other entity or CDN crawl is authorized. Test redirects, cached bytes and resumed cursors too. |
| SRC-06 | Publisher is approved but only navigation can be parsed | Reader is `navigation_only`; bounded listing discovery is allowed, document extraction is not. Admin UI separately shows authority, reader capability and coverage, with engineering responsible for the reader. **UI** |
| SRC-07 | One institution uses a gazette, an official portal and an evidenced organizer; another edition shares that organizer | All three channels can contribute evidence to the matching edition. Organizer authority does not attach its other contests. Equal filenames or common hostnames do not merge identities. |
| ENUM-01 | Root “Concursos,” year archives, explicit next page, two contest cards, menu PDF and contest PDF | Root/archive/next remain listing work; no synthetic root concurso or attachment task. Two specific candidates retain their card issuer/date/status/excerpt. The menu PDF is not a contest attachment; the evidenced PDF is. |
| ENUM-02 | HTML cards, JSON rows and spreadsheet rows describe the same candidate facts; publisher API hides generic Analista/Técnico records if sent IT-only filters, although their annexes contain IT | All adapters preserve typed facts/provenance. Assert outgoing query/body does not impose restrictive IT acquisition filters and both candidates are discovered. Missing dates stay null. Broken configured boundaries fail explicitly, without whole-page fallback. |
| ENUM-03 | Valid total/end-cursor/single-page terminal proof; then separate fixtures with missing next control, repeated cursor, hidden cap and page-two error | Only positive proof yields `bounded_complete` for the precise source/query/window. Failures retain cursor, gap reason and earlier results. Filtered-out records still count toward enumeration totals. No case claims nationwide completeness. |
| ENUM-04 | Server ignores requested date parameters; missing dates; empty legitimate day; HTML error response with HTTP 200 | Requested and observed periods differ explicitly. An ignored filter or missing date cannot certify five years. A validated empty partition completes only that partition; an error page does not count as empty or complete. |
| ENUM-05 | Frozen 2026-11-04 clock, originals dated 2021-11-03, 2021-11-04 and 2021-11-05; recent amendments to the oldest | Inclusive cutoff admits the latter two, excludes automatic deep discovery for the oldest, and never resets age from its amendment/fetch time. Unknown original dates stay inspectable. Explicit historical requests preserve their separate path. |
| ENUM-06 | Ambiguous record exhausts five page fetches, depth two, two previews or 120 active seconds; worker restarts repeatedly | Persist consumed budget and `inspection_incomplete`; no further automatic recursion and no false exclusion/completion. Explicit budget revision or changed semantic input can resume; unchanged rediscovery cannot. |
| ENUM-07 | Opaque `/files/783910.pdf` labeled “Anexo I” belongs to a verified contest card; “Edital de estágio” and “Edital de fomento” are separate candidates | Opaque file is inventoried/inspected without filename keywords. Clearly evidenced internship/funding items are excluded with reasons. A generic “Edital” without enough context remains bounded unknown, not automatically included or rejected. |
| ENUM-08 | Gazette publishes whole-edition PDFs with a partial table of contents, an undated opaque edition, relevant act after page one, second issuer and unreadable page | Date inspection retains unresolved editions. Indexing resumes page batches, discovers separate acts and reuses bytes. No whole-edition concurso exists. Only an exhaustive reconciled index or every-page inspection proves indexing complete; listing complete remains distinct from period searched. |

## 3. Identity, ownership and useful catalog results

| ID | Given / when | Required result |
| --- | --- | --- |
| ID-01 | Two issuers both use `01/2026` in the same gazette; one issuer also has `01/2025` | Three edition identities; issuer/notice/year evidence separates them. No gazette hostname, source label, menu text or shared URL becomes the employing institution. |
| ID-02 | Two URLs explicitly identify the same edition; provisional identity gains authoritative issuer/notice | One canonical workspace with preserved aliases/provenance; saved IDs resolve. Similar titles alone do not merge. Same URL reused for a new edition produces a different edition. |
| ID-03 | Authorization without roles; later one edital cites it, another does not; then an authorization explicitly supports two editais | Link only evidenced relationships. One authorization may have several editions without merging them. Preserve unknown IT and unallocated authorization scope; suppress a redundant standalone card only when its scope is accounted for. |
| ID-04 | Shared listing contains editions A/B, an old exam and unrelated amendment; a verified specific authorization/opening container has no edital number yet | Files attach only with positive per-edition proof. Proven container/act relationship admits its file despite missing number; absent proof remains unknown. A different concurso becomes its own candidate and cannot enlarge A's inventory. |
| ID-05 | One PDF contains two isolated acts or two role scopes; page order changes in a new version | Units keep separate facts/permissions. New version invalidates old page locators until revalidated. Neither shared bytes nor page numbers alone merge the acts or identities. |
| ID-06 | Generic Analista title; first page contains no specialties; IT role is in an annex; annex initially unreadable | IT stays unknown until adequate evidence arrives. Later validated annex confirms IT. No-IT exclusion requires sufficient role coverage; absent/unreadable pages cannot prove absence. |
| ID-07 | Permanent statutory/CLT, temporary, internship and simplified-selection documents use similar titles | Operative evidence controls regime/selection classification. Only qualifying permanent concursos enter the active IT catalog; exclusions retain the exact cited reason. Unsupported regime stays unresolved. |
| ID-08 | Partial role/block homologation, registration homologation, future homologation clause, final-result publication and whole-edition final homologation | Only actual applicable final homologation finalizes the covered scope. Other still-open IT roles remain eligible. Uncertain scope is visible. Closed/terminal work is stopped even before an opportunity record exists. |
| ID-09 | Closure then explicit reopening; delayed older amendment arrives last; official dates conflict | Reopening applies only to its referenced scope/date. Fetch order never overrides event chronology. Conflict produces an unresolved decision. Missing from a listing does not imply closure. |
| CAT-01 | Authorized with unknown roles; confirmed upcoming/open; edital with unknown registration; closed/finalized/suspended/cancelled | Active and preliminary views match design §6.3. Unknown registration is not “open.” No “prova encerrada” filter. Clock changes alone update known schedule status without redownloading all documents. **UI** |
| CAT-02 | Minimal verified identity/schedule/role facts ready while 100 supplementary files remain pending | Preliminary/confirmed projection publishes without awaiting those files. Unknown salary remains unknown. Counts distinguish confirmed opportunities, preliminary workspaces and documents. No private profile analysis for unresolved/closed records. **UI** |
| CAT-03 | Documents with valid publication dates, undated documents and events with different effective dates | Detail inventory is ordered by publication date, undated last; lifecycle timeline preserves effective dates separately. Each fact links to the correct URL/version/page or act. Unrelated/unconfirmed files are not silently cited as established evidence. **UI** |
| CAT-04 | Two accounts share public interests but own different saved contests, uploads and profiles | Shared public work is reused; private content, IDs, paths and ownership do not leak into public snapshots/chat/other account results. Closed saved records remain accessible; changing one account's scope does not delete another's data. |
| CAT-05 | Stored text is partial; chatbot is asked about a missing salary and about a verified table | Answer cites permitted stored evidence where available and explicitly reports missing/unprocessed evidence otherwise. It invents no salary and triggers no unrestricted crawl or long synchronous extraction. Model unavailable returns a clear dependency state. |
| CAT-06 | User refreshes twice during a running fetch, reloads, then changes selected geography while old work finishes | Request generations coalesce without losing the newer freshness demand. Reload preserves selections and does not start another full crawl. Old-scope results cannot appear in the new account view. Status shows actual source check and catalog publication times separately. **UI, PG** |

## 4. Versioning, queue growth and failures

| ID | Given / when | Required result |
| --- | --- | --- |
| QUEUE-01 | One admitted concurso/resource unit is rediscovered through 10,000 parent paths and two equivalent accounts | One canonical association and at most one queued/running reconciliation job. All distinct provenance is retained without 10,000 classifications. Same bytes/policy extract once. Repeat concurrently on PostgreSQL. **PG** |
| QUEUE-02 | 100 changed resource revisions arrive before any association work runs | All raw observations remain inspectable; one outstanding job targets the latest required generation, not 100 historical jobs. With two genuinely different concursos, there are two associations, not one incorrectly shared identity. |
| QUEUE-03 | A → B → A sequential changes, then the same changes while A is running | Ordered generations preserve the reversion even when A's bytes are reused. Sequential processing applies A again after B; coalesced processing reaches final A without processing every intermediate version. Historical observations survive. **PG** |
| QUEUE-04 | Worker starts revision N; N+1 becomes desired before result commit | Worker reads pinned N bytes throughout. Superseded completion leaves current facts and applied generation unchanged, then queues exactly one latest continuation. No mutable “latest document” lookup. Equivalent provenance/raw-only HTML changes do not create N+1. **PG** |
| QUEUE-05 | Refresh arrives while a fetch is running; that response satisfies only the older freshness request | Persist the new requested generation; perform one required subsequent check. Concurrent force refreshes coalesce; no request is accepted only in memory or lost because `enqueue()` returned no inserted row. **PG** |
| QUEUE-06 | Kill worker before commit; after atomic result/ack commit but before return; expire/reclaim lease during computation | Before-commit retry performs necessary work; after-commit retry does not duplicate facts or revert success. Old lease cannot mutate result/job state. A stale process's generic finish handler cannot undo atomic completion. **PG** |
| QUEUE-07 | Simultaneous first registration, apply, refresh, revocation and workspace alias merge | Enforced uniqueness and documented lock order prevent duplicate executable associations and deadlocks. Alias merge fences old workers, preserves provenance and produces one required canonical job. Use independent connections and deterministic barriers. **PG** |
| QUEUE-08 | Same HTML facts with only proven navigation/chrome changes; then altered schedule/table/document link/issuer; parser returns empty due to broken selector | Chrome change archives evidence without reclassification. Every relevant change invalidates semantics. Broken parsing never looks like unchanged/empty successful content. Policy revision can invalidate the projection. |
| QUEUE-09 | Identical bytes stored under a different archive path; meaningful query/path variations; signed URL | Archive-path-only change schedules no new extraction. URL identity preserves path case/query order/repeated parameters. Signed URL aliases require evidence; no unsafe blanket query stripping. |
| QUEUE-10 | One shared resource is allowed for A but unproven/revoked for B; A has another valid independent proof | Cached bytes grant B no access or association. A remains valid through its independent proof. No global resource rejection/retraction leaks one context's decision into another. Test authority revoked between start and commit. **PG** |
| QUEUE-11 | Same semantic revision/context is observed in many snapshots; later one new outgoing link appears | Link scan runs once per relevant revision/context/policy. Only new/revised child work is scheduled; old snapshot document arrays are not recursively rescanned. |
| QUEUE-12 | Failed generation exhausts attempts; unchanged rediscovery, resource-pressure yields and a genuinely new generation arrive | Unchanged events do not reset/revive failure. Yield preserves failure allowance. New input or explicit recovery may receive a fresh bounded budget, with prior failures retained. No perpetual self-retry loop. |

## 5. Extraction and fairness

| ID | Given / when | Required result |
| --- | --- | --- |
| PROC-01 | Multi-page PDF containing a misleading first page and later IT/salary table | Preview reads only its budget and is labeled preview. Native reading is page-bounded; verified useful text is stored once. Complete extraction is not claimed while relevant pages are missing. Actual existing CPU tools exercise at least one fixture. |
| PROC-02 | Damaged/truncated PDF, HTTP length mismatch, HTML disguised as PDF, valid scanned PDF and inconsistent numeric table | Integrity failure does not become accepted text. Valid scanned/weak pages escalate to existing layout/OCR, then bounded AI if available. Numeric mismatch remains unresolved until independently verified; no model output alone proves a salary. |
| PROC-03 | Native 9-page file; layout/OCR 3-page file; deliberately hung subprocess | First normal native turn reads no more than 8 pages; layout/OCR no more than 2. Timeout ends child work by 120 seconds plus the documented process-termination grace, preserves committed pages, and yields without indefinite lease renewal. Preview has its own 30-second bound. |
| PROC-04 | One 1,800-file workspace and two small ready workspaces; then add gazette editions, inspections, new files and continuous resume jobs | Initially each continuously ready workspace gets a turn within three successful admissions. With N ready subjects, assert N-turn bound across lanes. Historical indexing exposes only its bounded partition frontier. New files cannot lengthen an admitted turn; resume jobs cannot bypass fairness. |
| PROC-05 | Subject waits for layout/GPU/model/host; other subjects become ready; worker dies or loses DB renewal with CPU child alive | Waiting work releases admission and reacquires before running. Watchdog kills orphaned/unfenced child; its slot is not reused until confirmed termination, even after lease expiry. At most two controlled executions and one per subject. Shared-digest extraction has one sponsor. Stopped GPU services stay stopped. **PG** |
| PROC-06 | Disk pressure stops new downloads; already archived work exists; source is rate-limited | Existing extraction/publication can continue. Listing enumeration, current status checks and bounded retry bookkeeping are not coupled to a stalled download queue. Show each distinct bottleneck; do not raise concurrency automatically. |

## 6. Migration, rollback and operational truth

| ID | Given / when | Required result |
| --- | --- | --- |
| MIG-01 | Legacy catalog, private uploads, saved records, raw archives, mixed generic workspaces and old attachment jobs; run migration preview | No writes. Report exact counts and proposed mappings; ambiguous identity/ownership remains unresolved. No institution or edition invented to make migration counts match. |
| MIG-02 | Apply migration twice, interrupt batches, then revise a reader and change its evidenced website URL | Migration resumes idempotently. Organization/channel IDs, legacy aliases, subscriptions and prior evidence remain; only dependent coverage is invalidated by recipe change. Duplicate paths consolidate with provenance. Private ownership/public IDs survive and no original archive is deleted. |
| MIG-03 | Old worker holds a lease while route epoch changes; queued legacy work and a resource shared by legacy/v2 source cohorts exist | Old dispatch/continuation/commit are rejected. Shared-resource ownership has one protocol epoch independent of source cohort. No two writers can claim the shared URL; compatibility callers bridge or pause. Drain/fencing is recorded before activation. **PG** |
| MIG-04 | Shadow replay consumes archived inputs with projection/jobs restricted to an isolated namespace | Production public catalog, queue and private data remain unchanged. Comparison reports expected/missing candidates, false attachments, facts, request/byte counts and coverage claims—not merely “more items.” |
| MIG-05 | V2 cohort partially applied; catalog jobs queued/running; some associations have desired equal to applied; execute rollback then resume | Fence ingestion and publisher jobs. Restore affected catalog content under a new monotonic revision, preserving other cohorts. Legacy broad backlog stays paused. Resume explicitly rebuilds dirty projections from retained facts, without resetting applied generations/repeating extraction. No request/identity is lost or duplicated. **PG** |
| MIG-06 | Collection has pending authority, broken reader, failed page, waiting extraction and healthy source | Browser distinguishes every condition, responsible engineering/admin action and retry/dependency. Known inventory denominator and unknown inventory are separate. HTTP 200, parsed sample or zero queue never sets national completeness. **UI** |

## 7. Integrated release gate

Run the fixture chain with only an account's selections as input:

1. Enumerate an official directory, a paginated institutional listing, an organizer listing and a gazette-only edition.
2. Discover an authorization, an upcoming IT edital, an open IT edital, a generic unresolved role, an older closed edition, a homologated edition and an unrelated selection.
3. Stop model access and one publisher; keep deterministic discovery progressing and those dependencies visible.
4. Process enough evidence for active/preliminary decisions, leaving supplementary documents pending.
5. Refresh unchanged pages, then deliver a new amendment, duplicate paths and a content reversion.
6. Merge a provisional duplicate while another worker is running; expire one lease.
7. Verify final catalog/detail/chat access, exact expected IDs, evidence ownership, excluded reasons, coverage gaps and bounded task counts.

Pass conditions: every fixture-expected candidate is accounted for; every confirmed item satisfies its evidence requirements; zero unrelated document associations; zero private data leakage; no outstanding reconciliation job multiplicity; all applicable concurrency/fairness assertions pass. These are exact fixture assertions, not promises about unknown web content.

A release receipt must give each acceptance ID its executable test names, result, skipped reason if any, and artifact location. No unexplained skip is a pass. A failing live publisher does not excuse a failed deterministic fixture, and a passing fixture does not make a broken live reader healthy.

## 8. Timestamped official canaries

After deterministic gates, run a bounded crawler audit for verified official institutions representing the earlier gaps: CEFET-MG, ALMG, TCE-MG, TRF6, Banco Central and CGU; add a municipal institution, a JavaScript organizer and a PDF-only gazette. These are test cases, **not runtime defaults or hardcoded adapters**. Verify exact institutional identities, source authority, dates and selected workplace scope at test time.

Build the expected set from a finite, archived official listing/window, independently of Dentro's output. Record its pagination proof, each expected edition and the correct inclusion/exclusion/unknown reason. Include at least one authorization, one current eligible case and one terminal case when evidenced; use deterministic fixtures if the live selection does not presently contain that combination. Do not assert these named institutions currently have open IT positions without evidence.

For each canary, retain source/reader revision, start/end time, requested scope/window, archived listing/PDF hashes, observed paths, expected candidate set, actual set, missing/extra records, document ownership and unresolved gaps. A missing expected record or unexplained attachment blocks cutover of that source family. A verified inaccessible publisher is reported as blocked and cannot count as covered.

## 9. Verification commands for implementation

These commands exist in the current project documentation/scripts; they are to be run after implementation, not represented as results of this specification:

```sh
PYTHONPATH=backend python -m unittest discover -s backend/tests -v
PYTHONPATH=backend python -m unittest discover -s tests -v
```

From `frontend`:

```sh
npm test
npm run build
npx tsc --noEmit
```

Use the project's prepared Python/runtime image containing its existing dependencies. A missing dependency is an environment failure, not a reason to silently omit a suite or install packages without approval. PostgreSQL tests otherwise skip when `DENTRO_TEST_DATABASE_URL` is absent; the implementation must report that accurately and run them in isolation before concurrency release approval.

Retain and deliberately update existing regression tests rather than blindly preserving obsolete expectations: `test_contest_workspaces.py` currently expects slot retention while waiting for layout; `test_linked_resources.py` permits historical revision jobs without proving immutable reads. The new tests must expose and replace those behaviors. Keep existing transport, catalog lifecycle, public snapshot privacy, extraction verification and authorization tests.
