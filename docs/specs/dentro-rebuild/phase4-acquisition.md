# Refactor phase 4 — acquisition by platform, step by step

**Status:** step 4.1 committed 2026-11-28 as `53fc487d` (not deployed). Step 4.2 committed 2026-11-28 as `7bfc770c` (not deployed). Step 4.3 committed 2026-11-28 as `73a5dba1` (not deployed). Step 4.4a committed 2026-11-28 as `df9da931` (not deployed). Step 4.4b committed 2026-11-28 as `80a8c03e` (not deployed). Step 4.5a committed 2026-11-28 as `2914545f` (not deployed). Step 4.5b committed 2026-11-28 as `52d2b7e8` (not deployed). Step 4.5b2 committed 2026-11-28 as `23acb8d9` (not deployed). Step 4.5c committed 2026-11-28 (not deployed). This note splits the phase-4 bullets of the [refactor plan](refactor-plan.md), plus two findings from [phase 3](phase3-layers.md), into steps that can each be checked on their own.

## Steps

Steps 4.1–4.5 change structure only; their tests run locally. Steps 4.6–4.9 change what is stored or fetched, so they need gates (c) and (d) on iaia. Those gates only measure new code after a tagged redeploy, so the phase-2 to 4.5 changes should be deployed before 4.6 starts.

| Step | What changes | Checked by |
|---|---|---|
| **4.1 portal reader table** | `date_range._portal_inventory` was a chain of 33 `if protocol == ...` branches reaching 35 protocols. It is now `PORTAL_READERS`, a table from protocol to reader module, function and argument names. Each reader is still imported only when its protocol runs | a one-off proof that the old chain and the table make identical calls for all 35 protocols and 4 fallback profiles; new `test_portal_readers`; full suite |
| **4.2 act verifier table** | `catalog/act_intake` chose a replay verifier by portal protocol in three places: acts (4 protocols), availability (2) and organizer updates (2). These are now `VERIFIERS`, one table that says per protocol which item kinds its replay can verify. The choice by adapter or proof type (SINJ, DOU with the TRF6 proof, portal with the TRF5 diary proof) stays as code | a one-off proof: identical results and error messages in 32 cases; new `test_act_verifiers`; the 13 test modules that use `act_intake` match their 4.1 results |
| **4.3 shared HTML parser in core** | `blind/handoff_html.py` (the `ListingHTML` parser, no concurso terms) moves unchanged to `core/html.py`. Five helpers from `listings/scout_organizer` move there too, unchanged except for public names: `ReferralHTML`, `parse_referral_html`, `node_text`, `resolved_links`, `bare_host`. 23 helper importers and 20 `ListingHTML` importers updated | allow-list 234 → 215 pairs, none added; both catalog images unchanged; full suite |
| **4.4a transport primitives** | New foundation layer `rebuild/transport` between `delivery` and `registry` (decided 2026-11-28). `http.py`: `Response`, `SourceFailure`, `AlternateAddressTimeout`, `MIB`, `MAX_RESPONSE`, `read_bounded` (was `_read`), `issuer_contexts` from `range_http`, and `PublicHTTPS` from `institutions/source`. `bodies.py`: `retain`, `retain_pdf`, `retain_chunks` (was `_retain_chunks`). `spool.py`: `evidence/spool` unchanged (`git mv`). 271 files repointed | allow-list 215 → 201 pairs, none added; both images rebuilt from the generator; full suite |
| **4.4b iaia connection authority** | `store.boundary` (the check that a connection is an idle iaia application connection) moves next to `connect` in `institutions/sync.py`. Every importer of `boundary` and of `connect` through its re-export in `listings/runner` now imports both from `institutions.sync` (140 files). `store` and `range_store` stay in acquisition; see below | allow-list 201 → 190 pairs, none added; both images unchanged; full suite |
| **4.5a generic request** | `range_http._one_request` is split. The request itself (pinned public address, bounded read, failure mapping, address penalties) is now `transport.http.request`, with two parameters in place of publisher branches: `gzip_allowed`, and `session_cookie`, a prefix that keeps a single `Set-Cookie` value. `_one_request` keeps only the publisher decisions (TRF5 and AMM-MG session cookies; the CIGA/DOM-SC and Tocantins gzip hosts) and calls it | a one-off proof: identical results, exceptions, penalties, sent headers and connection closing in 1536 cases; full suite |
| **4.5b publisher rules** | New `listings/publisher_rules.py` holds every publisher constant and one rule object per platform: BA-IMAP, Assomasul, Roraima, Acre, TRF4, AMM-MG, CIGA and Senado. `OfficialFetch` asks all rules, in a fixed order, at each point where it used to branch on a publisher. `_one_request` takes its session-cookie and gzip decisions from `request_options`. 16 importers of the constants repointed; `_ciga_signed_storage` and `_roraima_form` become public. The TRF5 diary and AMM-MG calendar exchanges stay as `OfficialFetch` methods (4.5b2) | a one-off proof: 13 scenarios, 338 calls, identical results and final fetch state; full suite |
| **4.5b2 publisher exchanges** | The TRF5 diary and AMM-MG calendar methods leave `OfficialFetch`. Their publisher checks move verbatim to `range_trf5_form.diary_exchange` and `source_amm_mg.calendar`. `OfficialFetch` gains two generic methods in their place: `form_exchange` (one budget-checked request outside the cache and receipts, as the TRF5 form needs) and `session_request` (a recorded request that is never cached, as the AMM-MG calendar needs). `range_http` now names no publisher host | a one-off proof: 18 scenarios, 461 calls, identical results and final state; full suite |
| **4.5c fetch in transport** | The generic fetch is now `transport.fetch.ScopedFetch`, with the scope limits (`MAX_SCOPE_BYTES`, `MAX_SCOPE_REQUESTS`, `MAX_REQUEST_SECONDS`) and the empty `Rule` interface. It reads `self.rules`, empty by default. `range_retry_pages` moves to `transport/retry_pages.py`. `range_http` keeps `_one_request` and `OfficialFetch`, now a subclass that passes `publisher_rules.RULES`, sets `ciga_reader` and `ba_imap_reader`, and builds its default network from `_one_request`. The 52 importers of `OfficialFetch` are unchanged | proof against 4.5b2: 461 calls identical; default network bound identically; full suite |
| 4.6 one DOU intake | Merge `daily_dou_*` and `daily_edition_*`. `daily_dou_page_scope.py` has uncommitted GPT edits; this step waits until they are committed or dropped | gates (c) and (d) after deploy |
| 4.7 platform readers | Collapse per-publisher readers into platform readers with profiles, starting with Belo Horizonte, TRF4/5/6 and the Acre/Roraima/Tocantins month indexes | gates (c) and (d); blind run |
| 4.8 no concurso screening in acquisition | Acquisition keeps every edition and act; concurso filters (`range_content.PUBLICATION`, `range_member_archive`, `range_court_dates`, `range_handoff`, `blind/handoff*`) move to interpretation | gates (c) and (d); blind run; storage growth measured |
| 4.9 archive keyed by document digest | `dossier_original_archive`, `dossier_extraction_store` and migrations 0144/0163/0165/0169 stop using `contest_id` in keys. Needs a migration on the live iaia database and a rollback | migration rehearsal on a copy; gates (c) and (d) |

## Step 4.1 details

The table keeps every call exactly as the branches made it: the same function, the same arguments in the same order, and keyword arguments where the old branch used keywords (`profile=` for ALMG, TJMG and CMBH; `anchors=` for the active-index and Unimontes readers). Lookups for unknown protocols fall through to the same `inspect_archive`, `inspect_portal` and empty-result fallbacks as before.

**Proof of equivalence** (one-off, kept in the session scratchpad): the HEAD version of `date_range.py` and the new one were loaded side by side in the runtime image, with every reader function replaced by a recorder. Both versions made identical calls for all 35 protocols and for 4 fallback profiles (`archives` present, unknown protocol, `directory` present, empty). The set of protocols in the old chain equals the table's keys.

**What `test_portal_readers` checks from now on:**
- each reader function accepts the arguments the table passes (`inspect.signature(...).bind`);
- each reader module is at or below `date_range`'s layer. The table imports readers by name, so the import-layer test no longer sees these imports; this test replaces that check;
- every protocol configured in `range_sources.json` has a reader. Protocols such as `ciga-entity-daily` are set in code or in schedule rows, not in that file, so they are covered only by the first test.

**Full suite** (2026-11-28): 311 modules, 272 passed, 39 failed, the same 39 as the step-2.5 run, plus the two new test modules (`infra.test_layers`, `listings.test_portal_readers`), which pass. Three modules differ from the 2.5 run:
- `storage.test_interrupt` and `accounts.test_upload_retry` now pass or match 2.4; they were the two 2.5 regressions, fixed after that run.
- `evidence.test_handoff_pdf_runtime` had one error: a PDF transfer to the local MinIO exceeded its deadline. The module does not import `date_range`, and it passed twice when re-run alone. It is a timing-sensitive test that can fail under full-suite load, not a 4.1 regression.

The first full-suite attempt stopped at module 251 because the test runner could not recreate the MinIO bucket between modules, and the error text was discarded. `run_suite.py` now retries the recreate up to five times and reports MinIO's message if it still fails. The second attempt completed.

**Not changed:** `_daily_portal` still lists the daily protocols separately, and `_scan_day` still branches on the adapter (`dou`, `sinj`, `sigpub`, `geography`, `portal`, gazettes). Neither was part of the plan's 138-line finding. Folding `_daily_portal` into the table would change no behavior and can follow if wanted.

## Step 4.2 details

`VERIFIERS` maps each portal protocol to small functions, one per item kind it supports: `act` and `availability` take `(payload, directory, index)`, `organizer` takes `(payload, item, directory, profile)`. Each function imports its reader module on first use, as the branches did. An unknown protocol raises the same error messages as before (`No qualified official act verifier for this source`, `No qualified availability verifier for this source`, `No reviewed organizer reader for this checkpoint`).

**Why the adapter and proof-type choices stay as code.** They are three fixed branches checked before the protocol (SINJ by adapter; DOU by adapter, then the TRF6 proof type; portal plus the TRF5 diary proof type). Putting them in a table would mean importing the TRF5 and TRF6 modules when `act_intake` loads, to read their proof-type constants, and the three branches do not grow when a portal platform is added.

**Proof of equivalence** (one-off, in the session scratchpad): the HEAD and new `act_intake` were loaded side by side in the runtime image, with every reader replay function replaced by a recorder. 32 cases covered acts for each protocol and for a protocol with no verifier, availability items, organizer updates for both organizer protocols and for a protocol without one, a SINJ follow-up and a joint opening. Results and error messages were identical in every case.

**What `test_act_verifiers` checks from now on:** every protocol in `VERIFIERS` has a reader in `PORTAL_READERS` (otherwise no checkpoint could reach it), and each entry names only `act`, `availability` or `organizer`.

**Tests run:** `catalog.test_act_verifiers` and `infra.test_layers` pass; the 13 test modules that import `act_intake` gave the same results as in the 4.1 full run (`catalog.test_reader_catalog_delivery` fails in both; it is one of the 39). The full suite was not re-run for 4.2. The allow-list is unchanged.

## Step 4.3 details

**Why `core`, not `blind/handoff_html`.** The helpers subclass `ListingHTML`, which lived in `blind/handoff_html` (acquisition). Moving only the helpers there would still leave them above the registry modules that use them, and `handoff_html` already had three registry importers on the allow-list. `handoff_html` has no concurso vocabulary and imports only `core`, so the parser and the helpers both go to `core/html.py`. This follows step 2.1, which moved `normalized` and `dates` out of the same module.

**How it was done:** `git mv` kept the module's history. A scripted rewrite cut the five helpers out of `scout_organizer` byte for byte, appended them to `core/html.py` with the public names, and rewrote each import and bare use in the importers. Before writing anything it checked that no importer already defines one of the new names. `scout_organizer` keeps its concurso logic (`referrals`, `edital_corroborates`) and imports the helpers back from `core`. `listings/source_clic_index.py` defines its own `_text`; only its `ListingHTML` import changed. GPT's uncommitted files import neither module and were not touched. The evidence file `c-emater-official-opening-20260729.json` still names `blind/handoff_html`, because it records an earlier run.

**Allow-list:** 19 entries removed, none added: 16 imports of `scout_organizer` helpers and 3 registry imports of `blind/handoff_html` (`deepseek_scout`, `source_assomasul`, `source_recheck_advice`). `deepseek_scout` still imports `referrals` and `edital_corroborates`, which is a real registry → interpretation import.

**Full suite** (2026-11-28): 312 modules, 275 passed, 37 failed, against 272 and 39 in the 4.1 run. No module got worse. Two modules got better, and neither because of 4.3:
- `evidence.test_handoff_pdf_runtime` passed; it is the timing-sensitive test described under 4.1.
- `listings.test_archive_catchup` passed for the first time in these runs. Its three earlier failures and four errors reported `storage_floor`: the catch-up job refuses to run below a free-disk floor, and the Docker VM disk was 88% full. After Bruno removed the old containers and volumes it was 13% full. The 2.5 and 4.1 baselines therefore include one failing module caused by the environment.

Getting this run took four attempts. Three stopped in the test runner's own setup between modules (`mc rb`, `mc mb`, a `psql` call), because the Docker engine was failing and stalling commands: 336 containers, 196 networks (no free address pool left for new networks) and 44.8 GB of volumes. After the cleanup the run completed without a setup error.

## Step 4.4 details

**Why 4.4 is split, and what stays in `range_http`.** `_one_request` and `OfficialFetch` cannot move yet: they hold publisher rules (TRF5 and AMM-MG session-cookie filters, the gzip host list, the CIGA, Roraima, Acre and TRF4 form checks, the Senado PDF limit). A domain-free foundation layer must not contain those. Step 4.5 turns them into reader profiles; then both move to `transport`. Until then, the registry modules that call `_one_request` or `OfficialFetch` keep their allow-list entries.

**What 4.4 cannot fix.** About half of the registry → acquisition entries are registry modules running real readers or their private helpers to qualify a route: `range_archive.read_archive_html`, `dioe_archive`, `range_content._pdf_text`, `range_trf6_notices`, `range_pbh_recruitment` and others. Moving transport does not change those. They need a decision on how route qualification calls readers (for example, through the `PORTAL_READERS` table with a "qualify" entry). That is recorded here as open, not proposed for phase 4.

**How 4.4a was done:** definitions were cut byte for byte from `range_http` and `institutions/source` into `transport/http.py` and `transport/bodies.py`; only `_read` and `_retain_chunks` were renamed, since other packages import them. `range_http` and `institutions/source` import the names back for their own use. A scripted rewrite then repointed every importer, including aliased and parenthesised imports, and refused to run if a renamed private name clashed with a local name. `transport/http.MAX_RESPONSE` (48 MiB) is `range_http`'s value; `institutions/source` keeps its own, different `MAX_RESPONSE` (3 MiB).

**Full suite** (2026-11-28): 312 modules, 274 passed, 38 failed. One module differed from the 4.3 run: `institutions.test_institutions` had one error, because a test patched `rebuild.institutions.source.socket.getaddrinfo` to exercise the nonpublic-address check, and `source` no longer imports `socket`; the check now lives in `transport/http.PublicHTTPS`. The test now patches `rebuild.transport.http.socket.getaddrinfo` (the same shared `socket` module, so the test is unchanged in what it checks) and passes all 20 tests when re-run, as in 4.3. With that fix every module matches the 4.3 run.

**Not repointed:** GPT's uncommitted `test_supplemental_archive.py` still imports `Response` and `retain` from `range_http`. That keeps working, because `range_http` imports both for its own use.

**4.4b full suite** (2026-11-28): 312 modules, 275 passed, 37 failed, the same counts as the 4.3 run. The only difference from the 4.4a run is `institutions.test_institutions`, which passes now that its patch points at `transport.http`.

**Correction to the 4.4 decision (2026-11-28): `store` and `range_store` are not domain-free.** The decision assumed both could move to `transport`. Reading them shows otherwise: `range_store.commit` calls `reader_intake.prepare` and queues rows in `dentro_iaia_official_act_intake`, and `store.commit_page` parses pages with `listings/protocol.parse`. Moving them would make `transport` import acquisition. What registry used from them was small: `store.boundary` (5 imports, moved in 4.4b) and the checkpoint reads `range_store.previous` and `_current_locked` (4 imports). Those reads stay on the allow-list: registry modules reading date-range checkpoints is part of the open route-qualification question above. `transport` therefore holds only the HTTP primitives, body storage and PDF spooling; the plan's architecture table said "later the generic checkpoints"; that phrase is removed from the plan.

## Step 4.5a details

**Proof of equivalence** (one-off, in the session scratchpad): the committed `range_http._one_request` and the new wrapper plus `transport.http.request` were run side by side in the runtime image against a fake HTTPS connection. The matrix covered 8 URLs (the TRF5 diary and form, the AMM-MG home, the two DOM-SC gzip roots, Tocantins `/busca` and another path, an ordinary host), GET, POST and HEAD, with and without request headers, with and without `bounded_gzip`, with and without an address-penalty map, and 8 responses (several cookies, gzip body, duplicate session cookies, redirect, oversized length, timeout with and without an alternative address, connection reset). All 1536 cases gave the same result or exception, the same penalties, the same request headers sent and the same connection close. The cases reached every outcome: successful plain and gzip reads, redirects, both session-cookie filters, `AlternateAddressTimeout` with a penalty, and four kinds of `SourceFailure`.

**Full suite** (2026-11-28): 312 modules, 275 passed, 37 failed; every module matches the 4.4b run. The allow-list and both images are unchanged.

**Tests that patch `range_http._one_request`** (`test_daily`, `test_range_ba_imap`) still work: the wrapper keeps that name, and `OfficialFetch` still binds it at construction.

## Step 4.5b details

**The rule interface.** Each rule answers only what it has an opinion on and returns None otherwise: `authorize_first` (before the generic header checks; BA-IMAP and the Assomasul XHR request), `authorize_post` (after them; the Roraima, Acre and TRF4 forms), `public_post` (POST responses that are public bodies), `response_limit` (CIGA signed editions, Senado journals), `request_limit` (CIGA), `cache_key` and `public_headers` (BA-IMAP). The rules are consulted in the order the branches ran, so a request that two rules could match is decided as before. `OfficialFetch` keeps the `ciga_reader` and `ba_imap_reader` attributes, now computed by the rules, because `archive_signed_edition`'s subclass reads `ciga_reader`.

**Proof of equivalence** (one-off, in the session scratchpad): the committed and the new `OfficialFetch` were driven through the same scripted calls against the same fake network in the runtime image. 13 scenarios and 338 calls (later 348, see below) covered the accepted and the rejected path of every rule (each form with a valid body, an invalid body, wrong headers and a wrong root or parent; CIGA signed editions inside and outside the larger limit and redirected to storage or elsewhere; the CIGA request budget of 160 against the general 95; the Senado journal limit; a full BA-IMAP sequence with the Origin lookup, the exact-day archive POST, an original download and a repeated lookup served from cache with its CORS header; the AMM-MG calendar landing and form checks), plus the generic paths (redirect loops, HTTP errors, unseen parents, foreign hosts, referer, bearer and token checks, size and timeout bounds). Every call gave the same result or exception, and after each scenario the receipts (without timestamps), cache, seen URLs, counters, acquisitions and retained files were identical.

**A bug the first proof missed, found by the full suite.** The first version picked the request budget with `next((limit for rule in ... if (limit := rule.request_limit(self)) is not None), ...)`. An assignment expression inside a generator binds in the enclosing function, so it overwrote `_fetch`'s own `limit` argument with None. Only the single retry after an `AlternateAddressTimeout` passes `limit` on, so the first full suite failed one test (`listings.test_date_range`, `test_alternate_is_used_once_only_for_public_read_timeouts`) and the proof, whose fake network never raised that timeout, did not notice. The budget is now chosen with a plain loop. The proof gained two retry scenarios (with and without the page-resume cache: a timeout followed by a successful retry, a timeout on every attempt, a POST timeout, a smaller budget); with them it reports 3 differences against the buggy version and none against the fix (13 scenarios plus 2, 348 calls). `test_date_range` passes again (13 tests).

**Full suite after the fix** (2026-11-28): 312 modules, 275 passed, 37 failed; every module matches the 4.5a run.

**Allow-list:** 190 → 191. The added pair, `source_discovery_worker` → `publisher_rules`, is the CIGA size limit it already imported from `range_http`; its pair with `range_http` remains because it also calls `_one_request`.

## Step 4.5b2 details

**Proof of equivalence** (one-off, in the session scratchpad): the 4.5b proof was rerun against the committed 4.5b `range_http`, with five more scenarios that call the old fetch methods on the old fetch and the new reader functions on the new fetch. TRF5: the landing, months, list and edition phases with a valid session; a landing with a body, a malformed session cookie, a non-bytes body, an unknown phase, a wrong root, an HTTP redirect, and 95 further requests until the scope budget runs out. AMM-MG: the landing twice, the regular and extra calendar forms (the extra one answered with HTTP 500), a non-boolean `extra`, a short session cookie, a stray cookie on the landing, and a wrong root. All 461 calls across 18 scenarios gave the same result or exception and the same final fetch state. As before, the TRF5 exchanges leave no receipts.

**Full suite** (2026-11-28): 312 modules, 275 passed, 37 failed; every module matches the 4.5b run. The allow-list and both images are unchanged.

**Not changed:** `range_trf5_form` already imported `digest` without using it before this step; that is left as it was.

## Step 4.5c details

**What `transport` now holds and does not.** `transport/fetch.py` has no publisher host, form, limit or reader name, and no concurso term; publisher behavior reaches it only through the rules a caller passes. `range_http` is 30 lines: the publisher-aware `_one_request` and the `OfficialFetch` subclass that wires in `publisher_rules`.

**Proof of equivalence:** the 4.5b2 proof (18 scenarios, 461 calls, including the address-timeout retry) was rerun with the committed 4.5b2 `range_http` as the old side and gave identical results and final state. Because those scenarios inject their own network, a separate check compared the default network: for each combination of TLS contexts and page resumption, the old and new fetch bind the same function (`_one_request`) with the same arguments; a test that patches `range_http._one_request` still reaches a fetch constructed afterwards; `ciga_reader` is still set for a CIGA entity root.

**Kept for one uncommitted file:** `range_http` still imports `Response` and `retain`, unused, because GPT's uncommitted `test_supplemental_archive.py` imports them from there. The comment in `range_http` says so; remove both imports once that file is committed or repointed.

**Test patch moved:** `test_date_range` patched `range_http.time.monotonic`; `range_http` no longer imports `time`, so it patches `transport.fetch.time.monotonic` (the same shared `time` module).

**Full suite** (2026-11-28): 312 modules, 274 passed, 38 failed. The one difference from the 4.5b2 run is `listings.test_scout_banca_intake` (1 failure: `held` instead of `linked`), the clock-dependent test that fails between 21:00 and 24:00 São Paulo time; this run reached it at about 21:25. Re-run at 21:27 with the test database, it failed the same way on the committed 4.5b2 code (exported with `git archive`, run with its own copy of the runner) and on the 4.5c working tree, so the failure comes from the time of day, not from 4.5c. Every other module matches the 4.5b2 run.

**Allow-list unchanged (191).** The registry modules that fetch still use `range_http.OfficialFetch` or `_one_request`, which are now only generic code plus the publisher rules. Whether route qualification should use `ScopedFetch` with its own rules belongs to the open route-qualification question.

## Decision: where the shared transport goes

Phase 3 found that registry modules (source discovery) fetch pages through `range_http`, checkpoint through `store` and `range_store`, and run slices through `runner` (83 to 93 allow-list entries). The plan places registry below acquisition, which makes every one of those imports a violation.

Recommendation: create a foundation package (for example `rebuild/transport`) between `delivery` and `registry`, and move into it only the domain-free parts: `Response`, `SourceFailure`, the bounded read and request functions, `retain`, `OfficialFetch` without its publisher branches, `store` and `range_store`. Readers stay in acquisition. This needs one new entry in the layer order and an update to the plan's architecture table.

Strongest alternative: put source discovery above acquisition (registry as layer 3). Rejected because the registry is meant to be the lowest domain layer that every later domain reads, and archive readers would then be allowed to depend on discovery code.

**Decision (2026-11-28):** the recommendation above. `rebuild/transport` becomes a foundation layer between `delivery` and `registry`.
