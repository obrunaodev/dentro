# Official coverage remediation — small implementation tasks

Prepared 2026-11-06 against committed HEAD `642ee94`. **Planning only: none of the changes proposed below was implemented or deployed during this review.** Intended for Terra 6.1 light, one task at a time.

## 1. Diagnosis and evidence limits

The problem is not simply slow PDF extraction. There are separate failures before extraction and between extracted evidence and the public catalog:

1. Production has not activated the redesigned pipeline. The phase-four snapshot found compatibility release `50f11e5`, no ingestion routes and zero v2 discovery records. Local passing tests do not change production behavior.
2. The source inventory is incomplete. IFMG's DOU notice was found, but its institution portal was absent from the registry. No amount of retrying existing sources adds that missing route by itself.
3. Automatic reader acquisition supports narrower layouts than real official sites use. Reliable parsing requires additional declarative recipes and protocol capabilities, not permission to crawl whole websites.
4. An observed notice can remain queued while its old authorization stays public. CGU demonstrates this user-visible inconsistency; the audit does not establish that v2's lifecycle reducer itself is broken.
5. Existing monitoring confuses endpoint availability, successful enumeration and completed processing. Those must remain separate measurements.

Evidence: [phase-four report](../verification/ingestion-v2-phase-four.md), [runtime snapshot](../verification/ingestion-v2-phase-four-runtime.json), [nine comparisons](../verification/ingestion-v2-phase-four-comparison.json), [exact URL trace](../verification/ingestion-v2-phase-four-trace.json), [live probes](../verification/ingestion-v2-phase-four-live-results.json).

Those runtime observations are timestamped evidence, **not a fresh production inspection performed for this plan**. This review inspected local implementation and specifications. Before applying a production change, capture a fresh bounded read-only baseline. Do not repeat a nationwide crawl to refresh the baseline.

### Confirmed versus still unproven

| Finding | Evidence and consequence | Classification |
| --- | --- | --- |
| Legacy pipeline remains active | Snapshot has no v2 route or discovery record | Confirmed deployment gap at snapshot time |
| IFMG 1077/2026 missing | DOU workspace exists; institution registry search empty; active API omits it | Confirmed active omission on audit date |
| Grouped/datetime edital headers failed | Parser regression reproduced and fixed in `f928422` | Already fixed/tested locally; not deployed or backfilled |
| API endpoint health is misleading | `coverage_worker.check_source` calls `fetch(url, timeout=15)` without collector request parameters | Confirmed code mismatch; DOM/DOE bare 400/401 do not prove collector failure |
| Institution directory matching is restrictive | `_directory_website` requires parenthesized acronym, visible URL label and acronym inside hostname | Confirmed restriction; actual number of lost institutions not measured |
| Automatic institution listing acquisition is restrictive | `_definition` requires non-root path, one `main`, one `h1`, `article` cards, one link per card | Confirmed restriction; generic parser support may be broader |
| Older institutions can be omitted even with reachable channels | 150 selected definitions lack several explicit listing/pagination configuration keys | Configuration warning, not proof all 150 readers fail |
| Legacy authority assessment uses inference | `assess_source` invokes `_infer_identity`; research queues up to ten pending assessments per pass | Confirmed legacy path; v2 deterministic directory approval already exists |
| More than a million queued link jobs | Snapshot aggregate 1,154,844 | Confirmed backlog, not proof of deadlock or a completion ETA |
| CGU authorization is stale | Later opening/amendment queued; deadline passed; earlier authorization public | Confirmed end-to-end inconsistency; exact failing transition must be traced |
| TCE and CEFET candidates unresolved | Latest complete official evidence not established | Investigation tasks; do not assert missing active IT concursos |
| DF absent from saved preferences | Snapshot includes MG/BH only | Scope discrepancy, not permission to change user settings |

ALMG/TRF6 homologated editions and closed EMATER registration must not be added as active just to increase the catalog count. One confirmed active omission is a lower bound, not the complete missing list.

## 2. Non-negotiable execution limits

- Work on **one task ID per implementation turn** unless it finishes early and the user explicitly requests more. No parallel agents by default.
- Default task budget: **45 minutes**, with a 15-minute diagnostic checkpoint. Migration/cutover rehearsals have a maximum **90 minutes**. These are work limits, not promised completion times.
- At the limit, stop expanding the task. Save the exact failing test/receipt, partial diff and next concrete action. Do not replace a failed gate with “done.”
- Before changes: read `AGENTS.md`, this task, relevant existing functions/callers and its named acceptance IDs. The original design, acceptance and rollout documents remain normative.
- Use existing CPU containers, dependencies and PostgreSQL queue. No package installation, GPU workload, Docker/NVIDIA maintenance, whole-repository rewrite or blanket queue retry.
- Run the narrow reproducer, then affected SQLite/PostgreSQL integration tests. Do not repeatedly run all suites. PostgreSQL-required tests must execute rather than skip.
- Use an isolated committed checkout plus this task's changes. Preserve the current unrelated drafts. Do not deploy the shared dirty tree.
- One focused Conventional Commit per completed behavior, with its tests. Documentation-only tasks need document/receipt validation, not a fabricated runtime test claim.
- Production reads: read-only transaction, statement timeout, indexed exact identifiers and bounded results. Do not load every observation body or print credentials/private documents.
- No production writes during diagnostic tasks. Later migration/deployment tasks require the original rollout gates and existing authorization to be checked; this document itself does not authorize a cutover.
- Institution-specific URLs, selectors and evidence belong in versioned registry/configuration data or test fixtures, never institution-name branches in application code. Dynamic does not mean zero configuration.

### Completion receipt for every task

Record task ID; starting/ending commit; reproduced symptom; changed files; exact test commands and output; fixture versus live evidence; migration effect; strongest alternative rejected; and states separately: implemented / tested / built / deployed / activated. Report the next blocked task, not an undefined instruction to “review.”

## 3. Ordered work queue

Task IDs are implementation units, not promises that every item needs new code. If the required behavior already passes, retain the evidence and close the task without rewriting it.

| ID | Deliverable | Dependencies | Maximum minutes |
| --- | --- | --- | ---: |
| C01 | Clean release and deployment baseline | None | 30 |
| C02 | Protocol-aware health report | C01 | 45 |
| C03 | Directory website identity regression/fix | C01 | 45 |
| C04 | Typed directory-to-authority handoff | C03 | 45 |
| C05 | Selected-scope inventory gap ledger | C04 | 45 |
| C06 | First institution reader recipe | C04 | 45 |
| C07 | Pagination and archive coverage proof | C06 | 45 |
| C08 | Gazette issuer-to-institution follow-up | C04, C06 | 45 |
| C09 | Organizer rendered-page handoff | C06 | 45 |
| C10 | Existing notice identity repair preview | C01 | 45 |
| C11 | Authorization-to-edital lifecycle regression | C08, C09, C10 | 45 |
| C12 | Frozen missing-concurso acceptance set | C05–C11 | 45 |
| C13 | Legacy queue retirement manifest | C01, C10 | 45 |
| C14 | Production-copy upgrade/rollback rehearsal | C12, C13 | 90 |
| C15 | Controlled cohort deployment | C14 | 90 |
| C16 | Browser coverage and freshness verification | C15 | 45 |
| C17 | Expand coverage one reader family at a time | C16 | 45 per family |

C02 can finish independently of inventory work. C10/C13 can be prepared before the reader tasks. Do not activate production merely because the deployment task is next in the list: its gates must pass first.

## C01 — Establish a clean, reproducible baseline

**Problem:** local implementation, unfinished drafts and deployed release differ.

**Read:** `docs/specs/concurso-ingestion-v2-handoff.md`, rollout sections 4–5, phase-three/four reports, `ingestion_routes.py`, `ingestion_cutover.py`, `ingestion_schema.py`.

**Work:** capture local commit/status; classify each existing dirty file as excluded draft or explicit prerequisite. Record fresh deployed image/release, schema, route modes, active leases and queue counts in a bounded read-only receipt. Resolve actual worker/service configuration before suggesting commands. Build a clean release file manifest, not a release image yet.

**Acceptance:** no application or production mutation; clean snapshot excludes native-cache/reducer drafts unless separately completed; production/local versions clearly distinguished; every later task has a verified checkout. Never infer schema from a filename or old report.

**Alternative:** ship the shared tree. Reject because untested hooks and schema drafts can activate inadvertently.

## C02 — Make health checks match the protocol

**Problem:** bare URL checks label parameterized APIs failed while their configured collectors can work.

**Read:** `backend/app/coverage_worker.py`, `source_validation.py`, `backend/collectors/protocols.py`, `sources.py`, existing coverage tests.

**Work:** use the existing bounded configured probe or a shared request-construction boundary for a minimal valid request. Preserve separate fields for transport result, reader readiness and enumeration coverage. Do not invoke full collection from a health job. A publisher without a validated recipe remains unconfigured, not healthy by guess.

**Acceptance:** fixture bare endpoint returns 400 while valid configured query succeeds; report protocol success without claiming period coverage. True 401/403/timeout and HTTP-200 error pages remain explicit failures. Parameter/header secrets never enter receipts. Existing source revision and lease checks remain intact. Map SRC-06, ENUM-04, MIG-06.

**Alternative:** suppress all 400/401 statuses. Reject because real authorization/request failures would disappear.

## C03 — Remove accidental institution directory exclusions

**Problem:** `_directory_website` in `institution_inventory.py` requires an acronym in parentheses and a URL printed as anchor text. A legitimate “Site institucional” link can fail.

**Work:** first reproduce that failure with archived/synthetic directory HTML. Extend declarative directory fields to identify the explicit website link and institution identity within its row/detail. Reuse verified directory provenance, scope checks and stable IDs. Missing evidence stays unresolved. Do not infer identity merely from hostname resemblance.

**Acceptance:** site link with ordinary label and no acronym succeeds when directory evidence identifies it; footer/social/unrelated link rejected; conflicting identity unresolved; renamed hosts/institutions behave identically; repeat scan idempotent; failure in one detail does not stop later entries. Run `test_institution_inventory` and relevant authority tests. SRC-03–05.

**Alternative:** accept every external anchor. Reject because directories contain unrelated suppliers/social links.

## C04 — Connect inventory records to deterministic approval

**Problem:** legacy inventory creates pending registry entries and legacy research schedules model assessments. V2 already has `approve_directory_record`; do not implement a second trust system.

**Read:** `institution_inventory.py`, `research_workflow.py`, `source_agent.py`, `ingestion_directory.py`, `ingestion_authority.py`, `ingestion_discovery.py`.

**Work:** trace the actual directory job through typed retained records to v2 approval. Add the missing handoff only if the trace demonstrates it. Preserve immutable directory row/locator/issuer evidence and source revision. Route evidenced entries through existing deterministic authority; ambiguous entries remain pending. Model advice must not substitute for absent proof.

**Acceptance:** new institution from a trusted directory reaches reader acquisition with model endpoint unavailable; invented hostname and missing/wrong scope do not approve; revoked parent invalidates child; repeated refresh does not create another institution. SRC-03–05. Explicitly report whether current code already satisfied this path.

**Alternative:** increase model concurrency. Reject because that does not establish missing authority relationships and consumes shared GPUs.

## C05 — Track what the selected inventory still lacks

**Problem:** thousands of registry rows are not an independent list of all institutions that should have been searched.

**Read:** `institution_inventory.py`, `research_workflow.py`, `source_registry.py`, `ingestion_account_coverage.py`, `tools/audit_ingestion_coverage.py`.

**Work:** reuse existing directory targets to record expected institutions observed in each evidenced directory, directory partitions still unread, and publisher roles missing per institution. Store source/checksum/revision and limits of the directory. Distinguish missing institution, pending authority, missing reader and incomplete enumeration. Add an API/CLI receipt first; browser work belongs to C16. Do not add a parallel registry unless existing tables cannot express the contract.

**Acceptance:** a directory with three institutions and two configured readers reports the third as a gap; a failed directory partition leaves the denominator unknown; duplicates across directories do not count as extra institutions; unrelated user locations do not leak into counts. No nationwide percent when national inventory is unknown. SRC-01–04, MIG-06.

**Alternative:** use registry row count as denominator. Reject because it counts aliases/publishers and excludes institutions never discovered.

## C06 — Support the first real institution listing structure

**Problem:** automatic acquisition in `ingestion_institution_listing._definition` only understands a narrow `main/article` pattern. Phase-four probes prove readability, not a v2 reader.

**Work:** use IFMG as the first archived official fixture. Inspect the full directory and detail DOM. Prefer the existing generic record reader plus a declarative recipe. Extend selector capability only if needed, with a second differently named/layout fixture proving the extension is generic. Preserve card title, issuer, original date, selection kind and exact detail link. Do not equate a shared heading with one concurso.

**Read:** `ingestion_institution_listing.py`, `ingestion_institution_hierarchy.py`, `backend/collectors/listing_records.py`, `institution_sections.py`, `protocols.py`, institution acquisition tests.

**Acceptance:** ordinary concurso candidate retained; temporary/student selections receive separate dispositions; multiple links per card do not duplicate editions; sidebar/menu links remain navigation; no IT keyword required at acquisition; missing dates stay unknown. Exact current source namespace and redirects remain validated. ENUM-01/02/07, SRC-05/06.

**Alternative:** make the whole body a fallback record. Reject because it restores the junk-document problem.

## C07 — Prove pagination and historical enumeration

**Problem:** a readable page or current seven-day refresh cannot establish five-year recall. V2 already supports `current` and `historical` lanes; reuse them.

**Work:** add or correct declarative next-page/total/end evidence for the C06 family. Reconcile records counted before filtering, resume cursors across failure, retain actual observed date range. Test one paginated official archive separately (ALMG is a useful historical fixture, not an active expected item). Do not label a sample of three pages as complete. Prioritize current directory search while bounded historical enumeration continues.

**Read:** `ingestion_listing.py`, `ingestion_institution_listing.py`, existing listing/redirect/dead-recovery tests, collector pagination implementation located through callers.

**Acceptance:** page-two failure and hidden cap stay incomplete; repeated cursor stops with reason; positive exhausted total completes only its exact scope/window; ignored date filter cannot certify five years; first-page unknown dates are retained for inspection; unchanged refresh does not restart the historical frontier. ENUM-03–06.

**Alternative:** download every site's archive before showing anything. Reject because current opportunities need not wait for historical supplementary data.

## C08 — Follow an official notice to its institution

**Problem:** IFMG's DOU record exists but no institution follow-up was observed. Discovery must close this gap automatically.

**Work:** trace a typed gazette act with resolved issuer to the institution registry. Reuse a verified identity when present; otherwise create bounded institution-resolution work using official directories and literal evidenced links. Inspect existing proof-search/hierarchy mechanisms before adding a job. Do not fabricate domains from acronyms. Unknown issuer remains visible with a reason. Locate the exact competition page through its institution listing, then retain edition relationship evidence.

**Acceptance:** the archived IFMG DOU input plus independently verified official directory leads to the institution listing and same edition; no user URL is required; unrelated issuer does not attach; ambiguous short organization name remains unresolved; repeated observations coalesce resolution work. CPU only. SRC-03/07, ID acceptance cases.

**Alternative:** manually insert IFMG as a special case. Reject because the next unlisted institution would fail again. Official seed data is allowed, but must feed a reusable acquisition path.

## C09 — Verify organizer rendering reaches ingestion

**Problem:** existing browser fallback can render pages, but that alone proves neither complete organizer inventory nor correct attachment ownership.

**Read:** `ingestion_organizer_acquisition.py`, `ingestion_organizer_authority.py`, `ingestion_organizers.py`, `ingestion_organizer_refresh.py`, organizer acquisition tests and existing browser transport callers.

**Work:** replay an institution-to-organizer link (CGU) through exact endpoint authority, bounded render, typed documents and edition ownership. Diagnose TCE latest-document enumeration with the same family only after the basic fixture passes. Retain DOM/transport evidence and observed links. Add no browser dependency: use the existing fallback. If unsupported, report which handoff fails instead of widening authority.

**Acceptance:** model unavailable still works for proven links; organizer's other concursos and social/footer links are excluded; JS timeout retains resumable cause; changed parent/redirect invalidates proof; refresh preserves identity. TCE latest status remains unknown until operative evidence is read. SRC-05/07, ENUM-03, ownership tests.

**Alternative:** whitelist the entire organizer host. Reject because one banca serves many unrelated competitions.

## C10 — Repair existing unparsed identities safely

**Problem:** `f928422` fixes `notice_identifier` prospectively; existing null identities are not automatically corrected.

**Work:** reuse phase-two bounded legacy recovery/migration facilities. Produce a dry-run manifest of exact records whose retained official header now parses, with old/new identity and evidence hash. Re-admit from retained evidence in an isolated copy. Do not update identity columns directly without aliases/account-reference handling. Do not re-download every PDF.

**Read:** `notice_details.py`, `ingestion_admission.py`, `test_ingestion_phase_two_recovery.py`, `test_notice_identifier.py`, migration callers identified from those tests.

**Acceptance:** `1.077/2026` and `1077/2026` map to one edition for the same issuer; same number for another issuer stays separate; malformed/ambiguous header unchanged; repeated interrupted repair idempotent; aliases, saved records and citations preserved. Production preview does not write. ID and MIG-01/02.

**Alternative:** bulk regex-update titles/IDs. Reject because it can merge unrelated issuers and break saved references.

## C11 — Reconcile authorization and current lifecycle

**Problem:** CGU stays public as authorized while its subsequent opening is queued. The mechanism could be missing ingestion, identity relationship or publication; reproduce before changing reducers.

**Read:** `ingestion_authorizations.py`, `ingestion_admission.py`, `ingestion_projection.py`, `ingestion_publication.py`, publication and integrated-release tests.

**Work:** frozen-clock replay of authorization → opening → amendment → deadline passage → API. Use official CGU references as fixture evidence, not institution matching logic. Verify whether the existing authorization association suppresses/replaces the earlier listing correctly. Patch only the demonstrated failing boundary. A single authorization may lead to more than one edition: do not merge solely by institution.

**Acceptance:** one evidenced edition in active output while open; after its deadline neither that edition nor a fully superseded authorization remains active; genuinely unallocated authorization scope is not silently deleted; explicit reopening restores only affected roles/dates; unknown references do not auto-merge. ALMG/TRF6 finalization and partial-role finalization remain correct; Bacen/ANPD unknown-IT authorization labels preserved. ID/CAT and API regression tests.

**Alternative:** hide every authorization once any edital appears for the institution. Reject because authorizations can cover different roles or multiple editions.

## C12 — Establish an independent expected result set

**Problem:** higher catalog count does not prove improved recall.

**Work:** extend the phase-four comparison fixture with a frozen as-of date and official source evidence. For each case record expected disposition, missing metadata and exact last successful stage. Use the nine audited cases; resolve TCE/CEFET only from sufficient official evidence. Capture stable source URLs/checksums without temporary credentials or unnecessary candidate names. Compare both missing expected items and unexpected active items.

**Acceptance:** archived IFMG current opportunity recovered for the fixture date; CGU closed at that date excluded; Bacen/ANPD correctly labeled; homologated records excluded from active output; unresolved cases not counted as success or definite failure. Run selected-scope input → discovery → documents → CPU facts → authenticated API. No direct catalog insertion in fixture setup. Live canary expected status must be refreshed for its actual date.

**Alternative:** use PCI/AcheConcursos as authoritative expected status. Reject as truth source; they may supply independent discovery leads, but official evidence must determine inclusion.

## C13 — Bound the legacy backlog transition

**Problem:** replaying the million-job backlog can retain old amplification even after installing new code.

**Read:** `ingestion_routes.py`, `ingestion_resource_handoffs.py`, existing migration/route tests, rollout section 4.4.

**Work:** create a bounded dry-run migration manifest by task kind/owner/input generation. Classify proven necessary work, obsolete duplicates, ambiguous associations and live leases. Preserve original payload/state and reason. Reuse canonical desired/applied state; do not assume every legacy job is junk. Use indexed cursor batches and report query plans on a production-shaped copy.

**Acceptance:** no production cancellation; manifest reproducible and resumable; one desired association does not generate tasks per provenance path; stale worker fails after route epoch changes; affected live work drains/fences before retirement; ambiguous evidence retained. QUEUE and MIG-01–03.

**Alternative:** clear or retry the entire queue. Reject because clearing loses evidence/work and retrying recreates the bottleneck.

## C14 — Rehearse upgrade and rollback on a restored copy

**Problem:** isolated small tests do not prove a safe upgrade of existing data.

**Work:** restore a verified database/archive baseline into isolation; apply only the clean committed release and additive migrations; run C10/C13 manifests in batches; interrupt/restart once; run C12. Exercise `ingestion_cutover` checkpoint/restore/resume using actual caller contracts. Preserve private data without printing it. Document a concrete validated command sequence; do not invent CLI commands from function names.

**Acceptance:** migration twice creates no duplicate identities/jobs; saved IDs/preferences/uploads unchanged; stale producers rejected; rollback publishes a new monotonic revision; resume rebuilds projections without re-extracting unchanged bytes. Restoring a whole older database over later user writes is not routine rollback. MIG-01–05 execute on PostgreSQL.

**Alternative:** deploy then repair live. Reject because mixed producer ownership and user-reference loss are harder to recover.

## C15 — Deploy and activate one validated cohort

**Problem:** tested code must actually run, but deploying every source at once obscures failures.

**Work:** follow original rollout gates and the rehearsed C14 procedure. Inventory services, pin clean commit/image, capture checkpoint, drain/fence affected Dentro writers, switch shared-resource ownership safely, then activate one ready source cohort. Keep unready sources explicitly paused/legacy-compatible as the ownership contract permits. Never allow legacy/v2 simultaneous mutation of shared resources. Do not stop unrelated services.

**Acceptance:** release/image/schema/route epochs recorded; selected live candidate has its proper date-sensitive disposition; public snapshot revision advances; one forced and two scheduler-driven refresh cycles do not amplify work. Short staging cycles are not described as days of production stability. Rollback triggers include incorrect merges/attachments, stale writes or lost account references. Expansion remains blocked until these gates pass.

**Alternative:** merely restart workers on the new image. Reject because route activation, legacy ownership and reader readiness are separate controls.

## C16 — Verify the browser explains the actual state

**Problem:** users cannot tell missing sources from queued extraction or a stale public snapshot.

**Read:** `ingestion_account_coverage.py`, `research_workflow.py`, `frontend/src/collection-coverage.tsx`, `frontend/src/source-review.tsx`, `frontend/src/api.ts` (locate actual component paths before editing).

**Work:** verify current API/UI first. Add only missing distinctions: inventory unknown, authority pending, reader unsupported, partial listing, processing pending and publication stale. Show exact source/time/reason and a bounded retry action when applicable; engineering handles unsupported readers. Do not label every incomplete source a manual admin-review task. Confirm saved scope shown to the user matches persisted values; do not silently add DF.

**Acceptance:** browser reload retains preferences; forced refresh shows progress without continuous page reload; healthy/blocked sources distinguishable; confirmed versus preliminary counts agree with API; active/history separation correct; chatbot citations come from retained permitted text. No GPU quality test required for this UI contract. MIG-06 and original UI acceptance cases.

**Alternative:** show one “68 pending” number. Reject because the user cannot know whether a source is missing, inaccessible or still processing.

## C17 — Expand by reader family, not individual concurso patches

**Problem:** the initial cohort is not national coverage.

**Work:** take the highest-impact remaining inventory gap, group it by reusable directory/listing protocol, and repeat C03–C12 only where necessary. Each family is its own task/commit/receipt. Maintain executive/legislative/judicial/independent institutional coverage, valid government levels, direct/indirect administration and user workplace scope. TRT9 access investigation is one bounded family/access task: reproduce valid requests, inspect official alternate channels and existing browser fallback; do not bypass access controls or use infinite retries.

**Acceptance:** new institution with different names/hosts uses existing logic; unresolved publisher remains in denominator with reason; unavailable archive partitions stay incomplete; no nationwide claim until independently established. Report recall for enumerated fixtures/cohorts, not all Brazil. ETA may cover a frozen enumerated batch only.

**Alternative:** add a Python service per institution or hardcode known missing concursos. Reject because maintenance grows with every publisher and unknown institutions still remain absent.

## 4. Product decisions already settled

- Five years limits ordinary edition discovery, not a requirement to deeply process every historic supplementary document before publishing current opportunities.
- Federal workplace filtering must not filter away nationwide federal publishers prematurely. Actual workplaces determine inclusion; authorization location may remain unknown.
- IT eligibility is assessed after relevant candidate evidence is processed, not by requiring IT words in search requests or first-page anchors.
- Official source provenance is required; search engines/aggregators can be leads, never final authority.
- An institution may have several official publication channels. One URL is not necessarily one concurso, and one concurso can have many URLs.
- No broad trust relaxation: exact namespaces, edition identity, current leases and route epochs remain necessary.

## 5. How Terra should start

Start **C01 only**. Do not redo the architecture or implement all seventeen tasks in one turn. Once its receipt exists, start C02 and continue in dependency order. For each diagnostic branch, prove the failure before editing. If existing code passes, keep it and advance with evidence.

The strongest overall alternative is a clean-slate crawler followed by a full recrawl. Reject it: the existing v2 ownership, CPU processing, retry and lifecycle infrastructure already provides useful tested foundations. The smaller repair is to connect verified source inventory and reader acquisition to that pipeline, prove current catalog outcomes, then perform a controlled deployment.
