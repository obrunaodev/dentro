# Refactor phase 4 — acquisition by platform, step by step

**Status:** step 4.1 committed 2026-11-28 (not deployed). This note splits the phase-4 bullets of the [refactor plan](refactor-plan.md), plus two findings from [phase 3](phase3-layers.md), into steps that can each be checked on their own.

## Steps

Steps 4.1–4.5 change structure only; their tests run locally. Steps 4.6–4.9 change what is stored or fetched, so they need gates (c) and (d) on iaia. Those gates only measure new code after a tagged redeploy, so the phase-2 to 4.5 changes should be deployed before 4.6 starts.

| Step | What changes | Checked by |
|---|---|---|
| **4.1 portal reader table** | `date_range._portal_inventory` was a chain of 33 `if protocol == ...` branches reaching 35 protocols. It is now `PORTAL_READERS`, a table from protocol to reader module, function and argument names. Each reader is still imported only when its protocol runs | a one-off proof that the old chain and the table make identical calls for all 35 protocols and 4 fallback profiles; new `test_portal_readers`; full suite |
| 4.2 act verifier table | `catalog/act_intake._evidence` and `_item` pick a replay verifier by adapter, protocol and proof type through nested branches. Same treatment as 4.1 | as 4.1 |
| 4.3 shared HTML helpers | `_text`, `_links`, `_parse_referral_html`, `_ReferralHTML` and `_host` leave `listings/scout_organizer` for a module below registry, as public names. Removes 16 allow-list entries | layer test; full suite |
| 4.4 transport below registry | New foundation package `rebuild/transport` between `delivery` and `registry` (decided 2026-11-28). It receives the domain-free parts of `range_http` (`Response`, `SourceFailure`, bounded read and request, `retain`, `OfficialFetch` without publisher branches), `store` and `range_store`. The layer order, `layers.py` and the plan's architecture table gain the new layer | layer test (registry → acquisition entries drop); full suite |
| 4.5 publisher profiles | Per-publisher constants in `range_http` (TRF4 and TRF5 forms, Acre, Roraima, CIGA, AMM-MG, the Senado and CIGA size limits) move into the profiles of the readers that use them | full suite; `range_http` contains no publisher host |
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

## Decision: where the shared transport goes

Phase 3 found that registry modules (source discovery) fetch pages through `range_http`, checkpoint through `store` and `range_store`, and run slices through `runner` (83 to 93 allow-list entries). The plan places registry below acquisition, which makes every one of those imports a violation.

Recommendation: create a foundation package (for example `rebuild/transport`) between `delivery` and `registry`, and move into it only the domain-free parts: `Response`, `SourceFailure`, the bounded read and request functions, `retain`, `OfficialFetch` without its publisher branches, `store` and `range_store`. Readers stay in acquisition. This needs one new entry in the layer order and an update to the plan's architecture table.

Strongest alternative: put source discovery above acquisition (registry as layer 3). Rejected because the registry is meant to be the lowest domain layer that every later domain reads, and archive readers would then be allowed to depend on discovery code.

**Decision (2026-11-28):** the recommendation above. `rebuild/transport` becomes a foundation layer between `delivery` and `registry`.
