# Concurso ingestion v2 — implementation specification

Status: **proposed; not implemented or deployed by this document**. Prepared on 2026-11-04 against `7b88b8c`. The existing deployed crawler is not evidence that these requirements pass.

Read this specification with the [acceptance tests](concurso-ingestion-v2-acceptance.md) and [implementation and rollout plan](concurso-ingestion-v2-rollout.md). Requirements here replace conflicting ingestion behavior in older documents only when the corresponding release passes its gate. Existing security, account isolation and evidence retention requirements remain in force.

## 1. Outcome and boundaries

The user selects government levels, powers and locations. Dentro finds official concurso records, identifies each edition, inventories its own documents, processes the evidence needed for eligibility, and publishes useful current opportunities. Discovery must not depend on the user knowing a banca, institution URL or search expression.

The system must explain both outcomes: **why a discovered concurso appears or does not appear**, and **which sources have not yet been reliably searched**. Neither a small queue nor a successful HTTP request proves complete coverage.

Preserve these product rules:

- Preferences belong to the account and survive reloads: at most three states and three cities per state. Federal workplace selection comes from these preferences, not the location of an institution's headquarters.
- Government level and power are separate dimensions. Derive only valid level/power pairs from the saved independent selections: selecting federal + municipal and executive + judiciary must retain federal judiciary and municipal executive without generating municipal judiciary. Reject explicit invalid-only requests or selections with no valid pair, not the whole valid mixed selection. DF and its judicial institutions follow verified jurisdiction metadata, not a fabricated municipal judiciary. Independent institutions remain supported through their official publishing channels.
- Include concursos públicos for statutory or CLT employment. Exclude simplified, temporary, internship, procurement and funding selections when supported by evidence.
- Discover editions within the rolling five-year window, using the original publication date. A new download or amendment does not make an old edition new. Unknown dates remain unknown. Additional older editions require the existing explicit historical request workflow.
- Acquire candidate evidence without requiring IT words in an anchor or first page. Confirm IT eligibility from roles and specialties; “Analista” or “Técnico” alone is insufficient. Authorizations without defined roles may appear with **TI não confirmada**.
- Current opportunities are authorizations, editais with confirmed upcoming registration, and open registration. An edital whose registration status is unknown appears under **Em verificação**, not as confirmed open. Closed registration, final homologation, cancellation and suspended schedules leave the active opportunity list; retained records and their official documents remain accessible according to existing account rules.
- Initial catalog publication must not wait for all supplementary files. Salary, vacancies, dates and IT eligibility must be attributed or explicitly unknown.
- Private study uploads, personal profiles and chatbot access stay account-isolated. This redesign does not implement study plans, question analytics or new authentication.

The deployment remains the existing monorepo, Docker Compose, PostgreSQL and PostgreSQL job queue on the bare metal. No Redis, new broker, Kubernetes, DuckLake, model replacement or GPU runtime maintenance is required.

## 2. Verified failure mechanisms to remove

These are code observations, not an assertion that every named institution currently has an eligible open concurso.

| Current implementation | Consequence | Required replacement |
| --- | --- | --- |
| `collectors/protocols.py` emits root and anchor-only observations | Menus/listings can become document roots; dates and issuer context disappear | Typed listing records with preserved card/row context |
| `repository.py` calls `record_workspace()` but still registers roots when it returns `None` | Documents bypass concurso admission | One mandatory admission boundary before document scheduling |
| `source_validation.py` can propose `/` HTML readers from navigation | Readability is mistaken for usable enumeration | Independent authority, reader and coverage decisions |
| `linked_resources.py` includes parent/source/notice metadata in origin identity and fans out across origins | Repeated paths and changed HTML multiply attachment work | One reconciliation state per canonical concurso/resource unit; separate provenance edges |
| Attachment keys include an archive revision but `attachment_resource()` reads the latest document | Superseded work repeatedly processes current bytes | Capture an immutable input version when a task starts |
| `workspace_processing.py` reserves sessions until an inventory finishes | A large or waiting workspace can block all other workspaces | Finite page batches and fair admission |
| `sources.py` can end pagination when no next link is found | A partial listing can be reported complete | Reader-specific exhaustion proof and explicit gaps |

The prior production audit also found pending official sources, mixed inventories and hundreds of thousands of queued attachment jobs. Implementation must remeasure these before migration; those observations are not a current ETA or a fixed acceptance denominator.

## 3. Processing boundaries

```text
Saved account scope
    |
    v
Official institution / publisher registry
    | authority evidence + working reader
    v
Listing enumeration --------> navigation / archive continuation
    |                          (listing work only)
    v
Typed candidate records ---> bounded inspection if identity is unclear
    |
    v
Concurso identity + lifecycle evidence
    |                       \
    | current / unresolved   \ proven closed / outside scope
    v                         v
Owned document inventory    Retained metadata; no broad document crawl
    |
    v
Shared fetch -> immutable bytes -> CPU text -> layout / OCR -> bounded AI fallback
    |                                                        |
    +---- verified facts + unresolved fields <----------------+
    |
    v
Per-concurso reconciliation -> catalog projection -> account-filtered browser
```

“Owned” means there is evidence connecting a file to this concurso. It does not mean that Dentro owns the publisher's content.

Every stage persists its result and the next unit of work in one transaction. Processing is at least once: workers may retry, but repeated delivery cannot duplicate a concurso, association, extracted page or applied result.

## 4. Source discovery and trust

### 4.1 Three independent decisions

Extend the existing registry; do not introduce a second competing source registry.

| Decision | Persisted values | Meaning and handling |
| --- | --- | --- |
| Authority | Existing `pending`, `approved`, `rejected`, `seeded`, with approval evidence/method | Who officially publishes for this institution and scope. Seed provenance alone must not become new automatic approval. |
| Reader | `unconfigured`, `navigation_only`, `enumeration_ready`, `broken`, `unsupported` | Whether the configured reader can enumerate records. Engineering owns failed parsing and unsupported protocols. |
| Coverage | `unstarted`, `partial`, `bounded_complete`, `blocked` | Which declared listing/window was enumerated, with proof and gaps. Never a nationwide completeness claim. |

An approved publisher with `navigation_only` may discover listing endpoints through a bounded discovery task. It cannot start the general document pipeline. An approved, `enumeration_ready` source can collect even if the model service is unavailable.

Deterministic approval requires an archived, explicit institution link from an already trusted official directory or an isolated official act, matching the institution identifier and jurisdiction. Power, territory and publisher role require their own evidence or an explicit unresolved value. A directory proving an institution's website does not by itself prove a gazette serves it or an organizer runs its concurso. Persist parent URL, content hash, literal link, evidence location, institution ID, method, policy version and reviewer/service identity. A domain suffix, search result, acronym match or model confidence alone cannot approve a source. Rejected sources cannot be automatically reapproved by the same evidence.

Ambiguous candidates go to a bounded source-assessment task. The model may propose a URL or interpretation; the service must fetch and verify observed official evidence before activating it. Model unavailability produces `waiting_dependency`, visible in administration, and must not block deterministic candidates. Unresolved authority conflicts go to an administrator with the exact competing evidence. Extraction/configuration failures go to engineering with a reproducible receipt; do not ask users to repair JSON.

### 4.2 Authority is narrower than a hostname

Registry configuration must represent institution identity, government level, power, territorial coverage, source role, exact origin and permitted path prefixes. Add organizer as an explicit source role with evidence connecting it to an institution or concurso; an organizer's national listing is not automatically in every user's scope.

- Preserve namespaces such as `gov.br/<institution>/`; never turn them into permission to traverse all `gov.br`. Match path segments, so `/orgao-a` does not authorize `/orgao-ab`. Shared platforms also require the evidenced municipality/institution query discriminator.
- An official concurso page may authorize an exact linked CDN document. That permission does not authorize crawling the storage hostname.
- Gazette editions are shared containers. Their individual acts require boundaries and issuer evidence; the whole edition cannot inherit one concurso's identity.
- Recheck authority at request time, including redirects and resumed cursors. Preserve transport TLS, public-address/DNS validation and existing rejection of social/unrelated sources. Do not bypass authentication, CAPTCHA or access controls.
- A revoked permission stops new work for that context. Cached public bytes do not confer permission to attach them to another context.

Maintain expected source coverage by institution/scope and publisher role. The registry must expose missing institutions, unverified publisher links and unsupported readers separately. Directories are themselves versioned sources with coverage limits, not proof that all institutions in Brazil have been listed.

Use stable organization and channel IDs independent of URLs and reader revisions. Retain aliases to existing configuration-derived source IDs. A recipe correction must not duplicate subscriptions or erase longitudinal coverage; its new revision invalidates only the coverage claims that depend on the changed behavior.

## 5. Listing reader contract

Extend reusable protocol readers and database recipes, not files named after institutions or states. Configuration is data; arbitrary executable scripts in registry entries are prohibited.

Each enumeration result must contain:

| Field | Contract |
| --- | --- |
| `source_id`, `reader_revision`, `run_id`, `scope_hash` | Exact source/configuration/research context |
| `requested_window`, `observed_date_bounds` | Requested period separate from dates actually evidenced |
| `records` | Typed records below; no anonymous anchor dump |
| `continuation` | Observed next URL/cursor or configured date/page partition |
| `exhaustion` | Explicit proof type and evidence, or unknown |
| `gaps` | Failed pages, dates, repeated cursors, missing selectors, result caps and unsupported filtering |
| `receipt` | Archived response hash/URL, status, fetch time, counts and applicable limits |

Acquisition must enumerate the source's concurso/authorization population or a demonstrably exhaustive set of supported partitions. Do not send IT-only search terms or role filters as mandatory publisher-side filters: a generic Analista listing may reveal its IT specialty only in an annex. IT vocabulary may prioritize work and classify processed evidence. It cannot define discovery completeness. General search-engine results and unverified publisher search semantics are leads, not an exhaustive source inventory.

Record types are `navigation`, `listing`, `contest_candidate`, `publication`, `attachment` and `unresolved`. Preserve the containing card/row's title, excerpt, institution, literal date, parsed date with source, record ID/selector, target URL and relationship evidence. An archive/year link advances listing discovery. It never becomes a concurso or generic document root.

The same URL may contain multiple records. Define record identity from source + native record ID, or source + stable record locator + edition/act discriminator. A list position alone is not stable. When stable identity is unavailable, retain a provisional record with its archived evidence and do not merge on URL alone. A row containing several concursos must split into separately evidenced candidates or remain unresolved.

Completion requires a configured protocol contract: verified total/count reconciliation; explicit end cursor; or a validated terminal-page structure together with the expected pagination controls. Absence of a next link alone is insufficient. A date-filtered request whose server ignores dates cannot prove that period covered. Missing publication dates cannot establish the oldest covered date. Search caps must trigger date/other supported partitioning or an explicit coverage gap.

Receipts count raw rows, unique records, excluded records and unresolved records separately. Reconcile published totals against the correct unfiltered population, not just accepted concursos.

Persist successful pages and failed continuations atomically with their checkpoints. Empty legitimate partitions, broken selectors, HTML error pages with HTTP 200 and timeouts are different outcomes. Forced refresh does not erase unfinished pagination or failures from previous runs.

### 5.1 Bounded inspection, without premature rejection

Uncertain records receive a persisted inspection budget, not unrestricted recursion. Initial policy: at most **5 page fetches, depth 2, 2 directly related file previews and 120 seconds of active processing** per record revision. A file preview means first-page CPU inspection of an otherwise size-limited download; it is not a promise to transfer only one PDF page. Existing stricter transport limits still apply.

Inspection can establish an institution, edital ID, contest-specific page, document relationship or exclusion. A plain “Edital 01/2026” or opaque `Anexo I` link must not be discarded if its containing record establishes a concurso. Generic search/category pages are not admissible document roots.

Counters survive retries and process restarts. Exceeding the budget becomes `inspection_incomplete`, with consumed budget, missing facts and proposed recovery. A new semantic record revision or explicit operator-approved budget change can resume it; another scheduler tick cannot reset it. Suspicious or irrelevant pages cannot expand the search through their own outgoing links.

### 5.2 Gazette editions without article-level metadata

Some official gazettes expose only full edition PDFs. Requiring a known concurso before opening those files would make discovery impossible. Provide a separate **gazette indexing lane**, authorized by an evidenced official edition listing and its date partition, not by a generic homepage. Inventory undated edition links too; inspect their date/edition identity within the bounded candidate budget. Unresolved dates remain coverage gaps, not silently out-of-window records.

Prefer a verified article/search/feed reader where available. Otherwise inventory the edition, fetch its bounded-size PDF once, and inspect its table of contents or native text in finite page batches. Persist the page cursor and act boundaries. Continue remaining pages in later turns; absence of a concurso on page one cannot close the edition. Completion requires either a validated exhaustive index with reconciled entries/page ranges, or inspection of every page. Partial indexes and missing supplements cannot prove completion. Apply layout/OCR to unreadable pages or uncertain columns/act boundaries, with the same capacity limits as other extraction.

An identified act becomes its own typed record, with issuer, page range and uncertainty. Only then may it authorize a concurso workspace or related-document traversal. An edition with uncertain act boundaries or unreadable pages remains partially indexed. Do not assign all its acts to one institution or mark the edition fully searched. Native text reused from indexing must not be extracted again for each act.

Track `listing_enumeration`, `edition_indexing` and `candidate_processing` separately for the same source/window/reader revision. Listing 100 editions while indexing one does not mean the period has been searched. Supplementary candidate-document processing does not hold back a correctly completed edition index or an otherwise publishable opportunity.

This lane can require processing non-concurso pages when a publisher supplies no usable index. Measure that unavoidable indexing cost separately from avoidable unrelated attachment downloads. Keep resumable bounded partitions; do not promise a five-year gazette backfill without downloading any unrelated text.

## 6. Concurso identity, ownership and lifecycle

### 6.1 Identity

Retain `contest_workspaces` as the canonical processing entity and `opportunities` as the public projection. Extend their contracts rather than creating a parallel business object named “contest.”

Give each edition a stable internal ID. Record institution identity and evidenced opening notice identifiers as aliases with provenance. Normalize typography without inventing missing years or institutions. Never use a menu label as the issuer.

A provisional workspace requires specific concurso evidence from a record or official authorization. It can exist before full identity is known, with `identity_state=provisional`. A generic institution homepage or annual archive cannot create one. Later evidence can confirm or merge provisional records. Persist alias redirects so saved records and links survive merging. Ambiguous merges stay separate with a recorded conflict.

An authorization is an official event, not necessarily a one-to-one edition identifier. One authorization may fund several editais; one edition may have several related acts. Link them using official references and institution evidence. Do not merge all editais from one institution/year, and do not treat one gazette URL as one concurso. When an authorization is fully allocated to confirmed editions, suppress its duplicate standalone card while preserving the event and its links; unresolved remaining scope stays labeled.

### 6.2 Document ownership

Every eligible attachment needs one of these positive relationships:

1. A verified concurso-specific container links to the file within its content area.
2. An isolated official act explicitly references the edition/authorization and the document.
3. The document itself identifies a matching institution and edital; inspection was already bounded and authorized.

An unknown edital number grants no unrestricted ownership, but a verified concurso-specific container or isolated act can still establish relationships 1 or 2 before a number is known. Without one of the three positive relationships, ownership remains **unknown**. A shared institution listing cannot prove every file belongs to its first discovered concurso. A related contest found in a document becomes a new candidate, not another document in the original workspace.

Associate a whole-file unit or an evidenced act. Use a stable logical `unit_key`: `whole` for a whole file, or a persistent act identity backed by evidence. Store page ranges/boundary evidence separately for each resource revision. Page reflow must revalidate the locator without creating a duplicate logical association. Act splits/merges require explicit transitions and alias/conflict evidence. One PDF with two acts may have two units and two concursos; extraction of shared bytes can be reused while facts and permissions remain separate.

Keep inventory independent of download and extraction. Store document kind, publication/effective dates with citations, URL, provenance, relationship state and priority reason. Prioritize identity, current schedule, correction, suspension/cancellation/homologation and role requirements. Exams, answer keys and other historical comparison files remain inventoried but are not deeply processed for an unselected closed concurso.

### 6.3 Evidence states and catalog decisions

Keep separate fields for identity, lifecycle, IT eligibility, geography, employment regime, document processing and catalog inclusion. A successful PDF extraction does not confirm any of the other fields.

| Evidence | Active catalog behavior |
| --- | --- |
| In-scope official authorization; roles/location not yet specified | Show authorization with explicit unknown fields and the established institution/scope basis |
| IT role + eligible regime/workplace + confirmed future registration | Show **Edital publicado** |
| Same, with currently open registration | Show **Inscrições abertas** |
| Specific edital, but dates/IT/workplace/identity unresolved | Show preliminary **Em verificação**, separate from confirmed opportunity count; no profile analysis |
| Registration closed, cancelled, suspended or final homologation for the relevant scope | Exclude from active opportunities; preserve retained detail/chat and the reason |
| Proven unrelated, out of window, non-IT or unsupported employment type | Exclude from matching active catalog; keep the evidence/decision audit |

Absence from a refreshed listing does not prove cancellation. “Resultado final” is not automatically homologation. An exam date does not create a separate “prova encerrada” filter. A block/role-specific homologation changes only that scope; another still-open IT role must remain eligible. Store both publication and effective dates. Newer fetched evidence is not automatically a newer legal event. Explicit reopening can supersede an earlier closure. Conflicting current official evidence produces an unresolved decision, not an invented tie-break.

Evaluate terminal status directly from workspace evidence even if no opportunity has yet been published. Cancel unnecessary deep work as soon as terminal eligibility is proven; finish only minimum audit/classification work and any expressly retained detail requests. Official essential documents already collected remain queryable.

## 7. Persistence and bounded work contracts

The following names are **proposed schema/API contracts**, not a claim that tables already exist. R1 must settle their SQL migration and constraints before changing producers. Reuse existing tables where the listed invariants can be enforced; do not duplicate immutable archive bytes.

| Entity | Key and required data | Invariant |
| --- | --- | --- |
| `discovery_records` | Source + stable record key; type, revision, original evidence, inspection budget, outcome, workspace link | Navigation/listings cannot own concurso processing |
| `resource_versions` | Resource ID + monotonically increasing revision; digest, archive locator, media type, fetch receipt | Immutable input; repeated unchanged bytes do not create a new revision |
| Semantic input projections | Resource + policy + monotonic semantic generation; fingerprint, representative raw version and parsed evidence | Raw-only HTML changes do not create another classification generation |
| Extended `linked_resources` | Canonical URL in public security partition; current revision, checked time, requested/served refresh generation | One fetch target, not one copy per source or parent |
| `contest_resources` | Unique `(workspace_id, resource_id, unit_key)`; ownership evidence/state, desired/applied generation, desired input, processing state, retry data | One outstanding reconciliation task per association |
| `resource_provenance` | Association + evidence-edge identity; parent/record/source, raw revision and literal link | Many paths explain one association; paths do not multiply processing |
| `resource_link_scans` | Resource semantic revision + permission/context revision + reader policy; cursor/result | Scan new content once per relevant context; do not rescan a full observation snapshot |
| Gazette indexing progress | Edition resource revision + reader/policy + partition; indexed/unresolved pages, act locators | Resume edition indexing without treating the edition as a concurso |
| Extended workspace state | Identity aliases, lifecycle evidence, ready phase, last-served sequence, blocked reason and generation | A workspace is not a permanently reserved CPU slot |
| Processing turns | Scheduling subject, pinned input, stage/page bounds, policy, job/lease, slot, state/expiry | At most two executing controlled turns and one per subject; ownership survives crashes |
| `ingestion_routes` | Route ID, source/cohort or shared-resource protocol owner, mode, monotonically increasing epoch, cutover receipt | Exactly one producer protocol owns each cohort and each shared-resource stage |

Existing `source_runs`, `source_observations` and archived responses remain the evidence ledger. Existing `document_page_versions` retain extracted pages. Existing `worker_jobs` dispatch work. Catalog dirty generations and immutable publication snapshots remain the publication boundary. A new observation ledger row must not by itself schedule scanning of every old document again.

Projection/publisher work also needs an execution epoch fence during cutover and rollback. Publish restored or rebuilt content under a new monotonically increasing catalog revision; never rewind revision counters. When resuming after restoration, explicitly dirty/rebuild affected projections from retained canonical facts even if their associations already have `desired == applied`; do not repeat extraction to repair publication state.

Public fetch identity must preserve path case, meaningful/repeated query parameters and query order. Do not strip signed URLs or equate URLs solely because their filenames match. Verified aliases can point to shared bytes without granting host-wide authority. Private uploads stay in their own security partition and cannot become publicly addressable through a shared digest.

Resolve workspace aliases before association registration and again before result commit. Merge duplicate associations and their provenance transactionally; invalidate superseded execution ownership. Merging workspaces cannot leave two executable jobs for the same canonical association. Revalidate version-specific act units instead of merging them solely by page number.

Source cohorts own discovery independently, but shared public fetch/version/apply work has one global protocol owner/epoch. Before source-by-source v2 cutover, the compatibility release must route every legacy and new caller through that shared owner, or pause legacy callers. Per-source flags alone cannot fence a globally shared URL. Each execution receipt carries the exact source-route ID/epoch and shared-route ID/epoch that authorize its work.

### 7.1 Raw versions and semantic versions

Raw bytes are immutable and addressed by digest. If content changes A → B → A, retain three ordered observations/revisions, even if revisions 1 and 3 reuse the same byte object. An archive path change with identical bytes is not new content.

For HTML, a versioned reader may compute a semantic fingerprint from its declared content area: record identities, text, tables, dates, statuses and all relevant links/relationships. Exclude only proven navigation/chrome and noncontent scripts. Preserve record associations and meaningful order. Do not remove dates or query parameters merely because they look volatile. If parsing or scoping fails, mark the reader broken; never infer unchanged content from an empty projection. With no validated semantic projection, use the raw digest conservatively.

A raw-only change updates fetch evidence without retriggering classification of unchanged semantics. A changed document link, schedule, table, issuer or status must change the semantic revision. Policy changes explicitly invalidate affected projections. PDF extraction uses the raw digest plus extraction policy/options, not HTML normalization.

### 7.2 Reconciliation state machine

An association has `desired_generation >= applied_generation`. Effective input identity contains semantic generation for HTML (raw digest for PDFs), canonical institution/edition/unit, applicable permission scope, relationship decision, extraction/fact revision and policy versions. Pin a representative immutable raw revision and its version-specific unit locator for execution. Later semantically identical HTML fetches update provenance/freshness without changing that required input. Observation IDs, fetch timestamps, run IDs and additional equivalent provenance paths do not change generation. Generation increases only for changed effective inputs or explicit recovery; no-op refreshes must not reclassify.

| State | Meaning | Transition |
| --- | --- | --- |
| `idle` | Desired input applied | Changed input → `ready` |
| `ready` | One durable job exists | Lease claim/start → `running` |
| `running` | Worker processes a pinned input | Commit → `idle` or `ready`; dependency → `waiting`; bounded error → retry or `failed` |
| `waiting` | Required download/layout/OCR/agent or permission evidence unavailable | Dependency completion/change wakes one job; no CPU reservation |
| `failed` | Retry budget exhausted for this generation | Explicit recovery or genuinely new input; same scheduler tick cannot reset attempts |
| `suppressed` | Association irrelevant/revoked/terminal for automatic deep processing | Cheap fenced reconciliation updates/retracts affected current facts first; new qualifying evidence can readmit it |

Use a stable queue key such as `contest_resource:<association-id>`, never parent path + revision + timestamp. It names the association; the pinned generation/version belongs to the execution receipt. Existing generic `enqueue()` ignores a refresh of running work and `finish()` uses a separate transaction, so they cannot be reused unchanged for this contract.

Required sequence:

1. **Request:** under row locks, update desired input/generation and enqueue or mark the existing stable job dirty in the same transaction. A running job keeps its lease; the updated desired state guarantees a continuation.
2. **Start:** claim the queue lease, then pin desired generation, immutable version and context under a fenced transaction. Release locks before network/CPU work. Never resolve “latest document” afterward.
3. **Complete:** verify unexpired lease, route epochs, canonical alias ownership and current effective context. If pinned generation still equals desired generation, commit current result, applied generation and job acknowledgement atomically. If desired advanced, retain only permitted historical/cache artifacts, leave current facts and applied generation unchanged, clear this lease and queue the latest required generation once in the same transaction. Revocation or suppression applies the cheap current-state correction instead of scheduling obsolete deep work. Return an explicit already-acknowledged handler outcome so the worker does not call generic `finish()` again.
4. **Recover:** expired lease allows another worker to repeat the pinned computation or start the latest required generation. Idempotent result keys prevent duplicate facts/pages. A stale worker cannot apply results or acknowledge jobs. A crash after commit but before process return must not leave completed work marked failed by a second generic acknowledgement.

Use one documented lock order in request/start/completion/migration: route ownership, admission-pool/subject/turn ownership when needed, workspace/alias ownership in sorted ID order, resources in sorted ID order, associations in sorted ID order, then job rows. Resolve/recheck aliases under those locks in the committing transaction; if the needed lock set changes, retry from the beginning rather than acquire locks out of order. Generic queue claiming locks job rows only and commits before acquiring domain locks. No path may hold a job row while waiting for a resource row. Validate the actual SQL order with PostgreSQL concurrency tests.

A bounded repair sweep may enqueue `desired > applied` subjects only when their state is actionable. It must not resurrect suppressed subjects or exhausted failed generations. Revoked evidence invalidates only the affected current projection; independently valid evidence and other associations remain usable.

For N valid associations to one resource, a refresh may make N associations dirty, but it must not create work proportional to discovery paths or historical revisions. Extraction of identical public bytes/policy is shared; identity/lifecycle reconciliation remains per authorized association. Old versions remain evidence; they are not all required jobs for the current catalog.

## 8. CPU extraction and scheduling

Continue using native text, existing Docling, Tesseract and optional existing agent fallback. No weight editing or new extraction package is part of this plan.

First-page inspection is a preview. It can prioritize and identify evidence; it cannot label a multi-page edital fully processed or prove no IT roles. Status and ownership may be learned from the listing, later amendments or other pages. Essential relevant pages must remain scheduled until verified or explicitly unresolved.

Initial finite-batch policy:

- First-page native preview: one page, at most 30 seconds, with a subprocess timeout.
- Normal native extraction: at most 8 pages per turn, at most 120 seconds.
- Layout/OCR: at most 2 pages per turn, at most 120 seconds; preserve completed page caches.
- One ready batch per scheduling subject at a time; two admitted ingestion batches initially. A subject is a canonical workspace, a gazette edition-index task, or a bounded unresolved-record inspection. These are scheduler admissions, not a claim that every service on the machine uses only two CPU cores.
- Persist the executing turn/slot lease and enforce the admission limit transactionally. A running child retains its slot until exit. Waiting layout/OCR work releases the slot and must reacquire it before executing; no asynchronous worker may bypass the limit.
- On worker death or inability to renew its execution lease, immediately fence writes and terminate the owned process group through an independent supervisor/watchdog. Confirm exit before reclaiming its physical execution slot, or wait for an independently enforced hard deadline plus termination grace with verified termination. Lease expiry alone is not proof that an orphaned CPU child has stopped.
- Resource pressure yields without spending a failure attempt. A timed-out execution with no committed progress spends the bounded retry budget; it cannot renew forever. Successful partial progress checkpoints and yields. Child termination has a maximum 10-second grace after the stage deadline.

All values are persisted, validated processing policy with a revision. Benchmark before raising them. Retain existing container CPU/RAM limits and shared GPU admission; do not start stopped GPU services to pass this release.

Fairness uses persisted round-robin service order among ready subjects. A subject receives one batch, moves to the back at admission (including failed attempts), and releases its slot after execution. New ready arrivals join the back. Choose identity/currentness/essential pages before supplementary pages **within** a workspace. Shared-digest extraction has one sponsoring subject and one executing turn; other associations wait for the reusable result instead of reserving slots. With N continuously ready subjects, each must receive a turn within N successful admissions, excluding time genuinely waiting on a dependency. A `contest_resume` preference must not override this rule.

Historical gazette indexing must use a persisted source-partition cursor and expose only one ready edition per partition, not enqueue every edition as a ready scheduling subject. Default to one active historical partition per source. This bounds its ready-subject pressure while ensuring round-robin progress alongside current concurso evidence and current edition indexing. Report current and historical lanes separately; neither can secretly reserve all slots. The finite-batch tests include both lanes.

Page validation records missing/truncated text, unresolved pages and table/number conflicts. Escalate only affected pages/regions. AI output is a proposal requiring page citations and existing numeric/OCR checks, not authority. Chat reads stored permitted passages and states when processing is incomplete. It must not silently start an unrestricted crawl or hold the HTTP request waiting for full extraction.

## 9. Browser/API and operational visibility

Extend existing catalog, detail, coverage and administration surfaces. Proposed fields below must be implemented and tested together with the browser; backend-only fields do not satisfy this release.

`GET /api/collection/status` must summarize the account's scope with separate counts for missing/authority-pending/reader-blocked sources, enumerated candidate records, confirmed/preliminary/excluded concursos, distinct pending resource downloads and processing work. Include last successful source check, last catalog publication, refresh generation and current blocking reasons. Do not present raw queue length as concursos remaining.

`GET /api/coverage` must distinguish the known source inventory denominator, unknown institution coverage, bounded completed listings and explicit gaps. For PDF-only gazettes, expose listed editions, indexed editions, pending/unreadable pages and candidate processing separately. Never label a period searched merely because its edition URLs were listed. `national_coverage_verified` remains false until an independently defined national inventory and all its coverage conditions are actually satisfied.

Use the existing workspace/preliminary view for **Em verificação**. Each row shows missing facts, current processing phase and official source. Confirmed catalog count excludes preliminary rows. Detail lists this concurso's documents, ordered by evidenced publication date with undated items last, and a separately dated lifecycle timeline. Show unresolved document relationships separately; do not present them as established evidence.

Administration must show a plain-language cause, affected source/record/concurso, last attempt, next retry or blocked dependency, and engineering/admin ownership. Every excluded candidate keeps a machine-readable reason plus cited evidence. User configuration does not require manual source approval.

Daily refresh and **Buscar atualizações** use the same pipeline. A forced request records a refresh generation newer than the last successful check. Concurrent requests coalesce; a running older fetch cannot incorrectly satisfy a newer request. Source/host rate limits and bounded retry budgets still apply. Reloading the browser neither resets preferences nor creates another full crawl.

Metrics must separate discovery, fetch, extraction, verification and publication. Report completed units and newly arriving work in the same time interval. An ETA requires a stable, stated denominator and measured rate; blocked or not-yet-enumerated work cannot be assigned a precise completion time.

## 10. Decisions and rejected alternatives

| Decision | Strongest alternative | Why not choose it here |
| --- | --- | --- |
| Candidate-first, official structured discovery | Download every official page, classify later | Official sites still contain large amounts of unrelated material; it also loses ownership and lifecycle boundaries |
| Keep gazettes plus institution and organizer listings | Gazette-only discovery | Gazette coverage and historical search vary; institutional and organizer pages provide the document set and current context |
| Shared PostgreSQL work state | Separate crawler repository/API plus Redis queue | It adds deployment and consistency boundaries without solving admission, identity or version fan-out |
| Latest-required generation per association | Pin and execute every historical attachment job | Immutable pinning fixes wrong inputs but still performs obsolete work unrelated to the current catalog |
| Deterministic verified authority with bounded model help | Model decides every source and attachment | It makes basic discovery dependent on GPU/model availability and does not provide reproducible trust guarantees |
| Finite page turns | One whole concurso or whole PDF to completion | Large/slow files monopolize service and hide progress for other users |
| Unknowns visible, evidence-based exclusions | Strict keyword/metadata rejection before downloading | Sparse labels and late-page IT roles would recreate the missing-concurso problem |

Full nationwide coverage is an operating objective, not a guarantee established by this redesign. Release acceptance proves the defined fixture set and timestamped official canaries, preserves explicit gaps and makes extension repeatable.
