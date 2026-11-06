# Dentro ingestion: implementation handoff

Prepared 2026-11-05 for the next implementing agent. Read the project `AGENTS.md` first. This is an implementation brief, not evidence that ingestion v2 is deployed or complete.

## Time and cost limits

The user wants an actual improvement quickly and does not want another day spent on fragmented hardening.

- Time-box the first end-to-end milestone to **90 minutes of elapsed work**. At 30 and 60 minutes, check whether the selected real-source test is closer to passing. If blocked, state the exact blocker and choose the smallest safe way forward. At 90 minutes, stop and report precisely what works, what fails, and the next smallest change. Do not claim completion.
- Work on **one vertical path** first: official CEFET-MG listing → opening edital → linked final act → correct status in the authenticated discovery/catalog API. Then use the remaining time to address the highest-priority gaps in the original specification. Do not expand into a parallel crawler rewrite.
- Use no subagents by default; if parallel work demonstrably shortens this path, use at most one with a narrowly scoped task and minimal conversation history. Do not run repeated full-repository suites. Run the focused regression, relevant SQLite/PostgreSQL checks, then only broader checks justified by the touched code.
- Reuse existing dependencies, PostgreSQL queue, CPU workers and existing containers. Do not install packages or start GPU jobs. Preserve Cisca, BH Maps and all other shared service states and GPU settings.
- Keep an explicit short checklist. Make a focused Conventional Commit when a behavior and its tests are genuinely complete. Do not spend the whole budget preparing unconnected helper layers or documentation.

## Product and release boundaries

Users select government levels, powers and locations. The crawler discovers official concursos and their documents dynamically; the user must not supply an institution, bank, exact URL or hardcoded search term. The system should show only current eligible opportunities as active, with genuinely unknown ones labeled preliminary. Final homologation, cancellation and closed registration must not be presented as active. Preserve source citations and account isolation. See `docs/specs/concurso-ingestion-v2.md`, `concurso-ingestion-v2-acceptance.md` and `concurso-ingestion-v2-rollout.md` for the full contract.

The bare metal currently runs compatibility release `50f11e5` with schema 36. On 2026-11-05, read-only SSH verified `/home/iaia/dentro-current` points to `/home/iaia/dentro-releases/50f11e5-20261105T222243Z` and `dentro-api-1` is running. The redesigned v2 ingestion routes were **not activated** at that deployment. `docs/verification/ingestion-v2-deployment-50f11e5.md` records the verification, backup, and rollback limits. Do not claim newer commits or v2 are deployed.

Latest committed local head when this report was prepared: `2ebb660`. It includes `6ed9f41` and `fe7fa2a`. A compatibility deployment was previously authorized, but production activation and rollout must still satisfy the actual safety gates in the rollout specification. Do not deploy a dirty, untested worktree or activate a source merely to make it appear complete.

## The actual blocking failure

The official CEFET-MG page for Edital **02/2024** contains both its opening PDF and a link to **Edital 213/2025**, the final homologation act. The text immediately preceding the link expressly says the latter homologates the concurso governed by 02/2024. The linked PDF's operative paragraph independently names 02/2024. This is a later act about the *same* competition; 213/2025 is not a second opening edital.

The current crawler cannot establish that relationship:

1. `backend/app/ingestion_inspection_cpu.py` retains anchor text, headings and URL, but not the structural explanatory paragraph linking the two editais.
2. `backend/app/ingestion_container.py`, specifically `link_relationship()` / `edition_relationship()`, compares notice IDs in those retained headings and anchor labels. The act is retained as `unresolved / edition_relationship_unconfirmed`; it is not fetched as owned competition content.
3. `backend/app/ingestion_permissions.py` requires an `isolated_act` grant's unit locator and confirmed boundaries to come from the discovery record itself. The linked final act is a document attached to the already admitted opening record. A safe attachment proof needs its own verified unit relationship; do not mutate the original discovery record or weaken the existing rule globally. Grant `method` has a database CHECK over `container`, `isolated_act`, and `document_identity`; inspect the actual schema and callers before choosing a subtype or migration.
4. Without that relationship and permitted isolated evidence, event parsing never receives the verified final act. A preliminary 02/2024 entry can remain visible because the system has not proven it is finalized. **Do not fix this by guessing from the title, changing the stored status manually, or granting the entire Diário Oficial PDF to the concurso.**

The original publisher URL and evidence are in `docs/verification/ingestion-v2-cefet-canary.json`. The opening PDF is in `docs/verification/ingestion-v2-cefet-opening-canary.json`. The linked final PDF was fetched by the existing collector on the bare metal: 173,773 bytes, SHA-256 `669e3bd764087240bd72355fa3825f49a6d4925fd737f031ed29397f2ec08ad6`, five pages, published 24 April 2025. The literal URL is:

https://www.concursopublico.cefetmg.br/wp-content/uploads/sites/157/2025/04/EDITAL-N%C2%BA-213-DE-22-DE-ABRIL-DE-2025-EDITAL-N%C2%BA-213-DE-22-DE-ABRIL-DE-2025-DOU-Imprensa-Nacional.pdf

The ephemeral files `/tmp/dentro-cefet-homologation.pdf` and `/tmp/dentro-cefet-homologation-receipt.json` are currently on the Mac, but `/tmp` is not durable. The PDF includes names of candidates; avoid printing or committing unnecessary personal data. Verify its hash if reused. Preserve enough official evidence to reproduce the test without turning a specific institution, notice number, or URL into application logic.

## What already works locally

- `6ed9f41` adds generic extraction of numbered job descriptions. The original 76-page CEFET opening PDF yields a cited IT role on page 3. `backend/tests/test_ingestion_cefet_e2e.py` exercises actual source validation, listing, inspection, admission, CPU extraction, fact projection and the authenticated discovery API using archived official HTTP responses. The source authority is configured explicitly in this isolated fixture; this is not proof of automatic nationwide source acquisition. The result is preliminary because date, regime and workplace remain unconfirmed. See `docs/verification/ingestion-v2-cefet-end-to-end.md`.
- `2ebb660` recognizes the actual whole-competition homologation wording while rejecting explicit partial/role restrictions. Parser policy is now revision 14. The exact original PDF checksum and first-page parser result were verified. **This does not connect the act to the concurso.** See `docs/verification/ingestion-v2-cefet-final-act.md`.
- `fe7fa2a` recognizes the executive issuer in both original CGU opening PDFs. The official CGU page reports that registration ended 4 November 2026; as of 5 November it is not an active canary without later official evidence of reopening. The organizer bundle path is not complete.
- Combined committed `6ed9f41` verification: `Ran 21 tests in 37.777s` / `OK`, including the actual archived CEFET path against SQLite and PostgreSQL. The frozen `2ebb660` event/lifecycle/HTML/CEFET check: `Ran 51 tests in 32.845s` / `OK`; actual final-act PDF parsing was separately verified against the frozen tree. These checks are focused, not a full release gate or browser test.

## Required first implementation

Use the existing modules and inspect their actual signatures before editing:

1. Preserve a bounded, replayable relationship from the official competition page to the **exact observed** linked act. It must retain original archive hash, structural locator, literal URL/anchor, paragraph text and current source/reader/record context. Avoid relying on a domain name or a title alone. Use generic rules and reject ambiguous or conflicting relationships.
2. Use the existing fair, bounded, CPU-only inspection and fetch mechanisms. Fetch only the exact observed public PDF under the current publisher permission; respect timeouts, byte limits, replay/idempotence and the existing inspection budget. Treat it as an **unowned preview** until independently verified. Do not follow arbitrary links from the PDF.
3. Validate the act's current bytes, issuer, original edition reference and actual contents. The current CEFET act is five pages, so an opening-style two-page preview cannot prove the full document contains no relevant restriction. Process it in finite turns and use verified end-of-file/page count when establishing the exact isolated unit; retain uncertainty if evidence is missing, a reference conflicts, a page is unreadable, or scope is partial. An isolated paragraph is not proof that the whole Diário Oficial belongs to the concurso.
4. Introduce a narrowly defined, revalidated proof for the resulting attachment/unit. The existing owned-resource permission and route/lease fences must remain valid for other sources; source revocation, changed original page, changed act bytes, conflicting edition/issuer, stale worker, or changed canonical workspace must invalidate the old proof. Keep the fetched original URL and page/line/hash citations.
5. Reuse the existing extraction/fact/projection pipeline to propagate the proven final event. In the authenticated user-facing API, the 02/2024 item must no longer appear as active or ordinary preliminary once its finalization is established. Preserve historical/saved access under existing rules; do not delete official evidence. Test the actual API contract, not only a helper. A browser check is required before claiming browser behavior.

Relevant code boundaries: `ingestion_inspection_cpu.py`, `ingestion_container.py`, `ingestion_lead_inspection.py`, `ingestion_permissions.py`, `ingestion_inventory.py`, `ingestion_gazette.py`, `ingestion_extraction.py`, `ingestion_facts.py`, `ingestion_events.py`, `ingestion_projection.py`, `ingestion_publication.py`, `workspace_views.py`, `worker.py` and `job_queue.py`. Existing code is authoritative; do not invent APIs or bypass its trust and transaction boundaries.

## Focused acceptance tests

At minimum add and run:

- Original archived CEFET listing and opening PDF, followed by the actual 213/2025 act: one canonical edition, verified 02/2024 relationship, cited `finalized` event, no active/preliminary listing after finalization, and no duplicate competition. A deterministic fixture may retain only the necessary non-personal original act passage if reproducing full bytes is impractical; clearly distinguish that from testing the original PDF.
- Current page with a changed link/paragraph, wrong edition, wrong issuer, a partial act, unreadable or unprocessed pages, an ambiguous second act, altered PDF hash and a stale lease: no incorrect owned grant or final status. Test that explicit role-specific homologation never closes other roles.
- Repeated refresh/retry and two observed paths to the same act must not create duplicate jobs, grants, workspaces or repeated extraction. Reuse exact immutable evidence and recheck current ownership before committing.
- Run focused logic tests and an integration replay with real SQLite and PostgreSQL. Preserve the previously passing CEFET extraction and executive-issuer tests. If using HTTP fixtures, say so; they are not a live crawl. If testing a real publisher, retain status, source URL, checksum and time without claiming complete coverage.

The test container and PostgreSQL service already available locally are `dentro-ingestion-v2:test` and `dentro-ingestion-v2-postgres` on Docker network `dentro-ingestion-v2-test`. The PostgreSQL DSN is `postgresql://postgres@dentro-ingestion-v2-postgres/dentro_test`; the test runtime needs `PYTHONPATH=backend:backend/tests`. `DENTRO_DOWNLOAD_RESERVE_BYTES=0` is a **test-container-only** setting needed for its small temporary filesystem; do not change the production disk reserve. Use isolated test databases and a frozen committed tree plus only your intended changes so unrelated unfinished work cannot contaminate the result.

## Existing uncommitted work: preserve, do not ship blindly

The shared working tree contains drafts from the previous parallel attempt. They are not proof of completed features, and some hooks activate merely by running the whole tree. Do not reset, delete, or stage them accidentally. Inspect `git status` first.

- `backend/app/ingestion_linked_act_policy.py`: **unwired and untested** draft for paragraph replay and a bounded act unit. It currently has very restrictive wording, including a specific style of official title/declaration. Treat it as exploratory; review and generalize or replace it as necessary. It has no worker, grant, integration test or production effect.
- Schema 38 native-grant cache draft: modified `dispatcher.py`, `ingestion_hierarchy_invalidation.py`, `ingestion_schema.py`, `main.py`; new `ingestion_native_cache.py`, `ingestion_native_cache_inputs.py`, `test_ingestion_native_cache.py`. It is unfinished; expanded tests had two fixture-expectation failures that were corrected but not rerun, and later changes are unverified. Its purpose is preventing stale cached facts after native proof changes. Do not include it in a release without finishing and testing it.
- Schema 39 aggregation draft: modified `ingestion_facts.py` and a small schema append; new `ingestion_projection_reduction_schema.py`, `ingestion_projection_values.py`, `ingestion_projection_frameworks.py`, `test_ingestion_projection_outbox.py`, `test_ingestion_projection_values.py`. The committed storage foundation is `d8b65cd`, but reducer/publication integration is unfinished and later draft changes are untested. Do not treat its existence as a working projection.
- `ingestion_projection_event_phase.py` and `test_ingestion_projection_event_phase.py` are uncommitted, unwired draft helpers from the same aggregation effort. A frozen 16-test SQLite/PostgreSQL run passed, but that does not validate integration.
- Uncommitted CGU organizer bundle work was removed from the shared tree after preservation; `/tmp/dentro-auxiliary-bundle-draft` and `/tmp/dentro-auxiliary-bundle-shared-draft.patch` contain a temporary copy. These are untested worker/admission drafts and `/tmp` may disappear. The committed `fe7fa2a` issuer fix remains in Git.

`ingestion_schema.py` is shared by the schema 38 and 39 drafts. If applying or isolating either, preserve the other and verify PostgreSQL initialization order; an earlier draft failed because a foreign key was created before its target table.

## After the first milestone

Compare the implementation against the original three specification documents. In particular, full nationwide official-source inventory and recall, organizer-bundle admission, complete role-inventory evidence, large-fact aggregation, actual browser acceptance, a current active official-source canary, production-copy upgrade and rollback rehearsal, and controlled v2 cohort activation are **not established** by the CEFET preliminary replay. Do not promise an ETA for nationwide completion while the denominator is unknown. Decide what can be completed within the remaining time and report the rest accurately.

The strongest alternative is to directly associate all files under the official competition page or trust a homologation title. Reject it: one page can link a Diário Oficial edition or an unrelated amendment, and a mistaken global finalization can hide an active concurso. A bounded preview with an independently verified edition and issuer provides a concrete, testable relationship.
