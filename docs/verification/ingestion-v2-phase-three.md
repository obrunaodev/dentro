# Phase three: complete workflow validation

Validated on 2026-11-06 against an isolated release snapshot based on `0fc010b`, with only the changes described here. The production deployment and v2 activation settings were not changed. Pre-existing native-cache and aggregation drafts were excluded from the test tree and remain uncommitted.

## Workflow exercised

| Step | Evidence and result |
| --- | --- |
| Account selects government levels, branches and locations | Real account/research API and queue tests discover the configured institution sources. The browser automatically signs in to the synthetic admin account; saving Executive plus Legislative survives a full reload. |
| Source listing becomes a canonical concurso | Integrated tests run listing, admission, permitted PDF acquisition, materialization, CPU extraction, facts, projection and publication. Renaming the fixture institution, host, state and notice preserves the same behavior. |
| Organizer documents remain restricted to their concurso | The integration test acquires an organizer reader from the institution's observed link and accepts only the owned PDF; navigation content and another competition's document do not acquire ownership. |
| Unknown information remains explicit | Authorization tests retain unconfirmed roles; missing readers remain visible. The browser shows two active opportunities and one separate preliminary discovery. |
| Closed and finalized concursos leave the active view | The integrated fixture excludes closed registration and whole-contest homologation from active opportunities. A previously published opportunity can remain stored for saved/history access; the authenticated active API hides it. |
| Publications stay together and ordered | The new timeline test submits documents in reverse order and verifies opening, amendment, partial result and final result belong to one workspace, with chronological library/chat order. |
| Partial homologation does not close unrelated IT roles | The new timeline test verifies an exact administrative-role result leaves the IT opportunity active. Replacing the opening PDF so that the administrative title is no longer evidenced retracts that conclusion; restoring the original bytes restores it. |
| Repeat refresh and interrupted work | Existing integrated cases check byte replacement/reversion, expired worker leases, unchanged refresh without duplicate processing, publisher waits and revoked source authority. |
| Manual browser refresh | Saving preferences completes one refresh; clicking **Buscar atualizações** completes a second refresh through the actual API/queue using captured synthetic publisher bytes. The fixture reports `completed_refreshes: 2` and `error: null`. Unchanged content correctly needs no new catalog publication. |
| Chat uses stored official text and account scope | Browser chat returns a source/page citation from the selected workspace's stored page. Backend checks verify another account's private profile and unrelated concurso documents are absent. The model I/O is a clearly labeled deterministic substitute; model accuracy and GPU execution were not tested. |

The browser receipt is [ingestion-v2-phase-three-browser.json](ingestion-v2-phase-three-browser.json). The screenshot uses synthetic data and an explicitly labeled test answer:

![Isolated chat with stored text and page citation](ingestion-v2-phase-three-chat.jpg)

## Defect found and corrected

Previously, fact extraction retained only positively identified IT roles. A later publication naming a non-IT role on a different document could not match that role, so its scope remained unresolved. Conservative lifecycle handling then hid the entire otherwise eligible concurso as preliminary.

Page facts now also retain a separate `scope_roles` inventory of explicitly evidenced titles. This does not classify those titles as IT or add them to the opportunity's eligible roles. Projection resolves an unresolved event only when every operative citation explicitly names one exact current title. Its `scope_evidence` cites the title's source page; the original event citation remains intact. Unknown titles, multiple roles, ambiguous identities and location/block restrictions remain unresolved.

Parser revision 15 makes existing accepted text eligible for fact refresh under the revised policy. It does not require another PDF download or a model call. Current document-version, authority and ownership fences still govern which facts projection can use.

The strongest alternative considered was ignoring an unresolved role-specific event. It was rejected because it could keep a genuinely finalized IT opportunity active. Matching a currently evidenced title fixes the demonstrated case without guessing the effect of an unreadable or ambiguous act.

## Live official-source checks

`tools/check_ingestion_sources.py` used the existing bounded crawler transport and HTML inspection parser on three explicit official URLs, with a twenty-second request timeout and the existing byte limit. It fetched no linked PDFs and activated no source routes.

The CEFET executive page, ALMG legislative page and TRF6 judiciary page all returned readable declared content scopes. The receipt records HTTP status, final URL, time, bytes, SHA-256 and observed link counts, without storing page bodies or candidate data: [ingestion-v2-phase-three-live-results.json](ingestion-v2-phase-three-live-results.json).

The first probe rejected ALMG's redirect and used an empty `main` scope on TRF6. The validation manifest was corrected using the observed official redirect and the actual page container; production URL permissions were not broadened. The final output was:

```json
{"sources": 3, "transport_successes": 3, "readable_scopes": 3}
```

These are transport/parser checks, not proof of complete pagination, source authority acquisition, active eligibility or nationwide recall. Every result deliberately records `counts_as_covered: false`. The archived CEFET opening replay separately exercises actual CPU PDF processing; it remains preliminary when required eligibility evidence is missing. The original full final-act/layout replay is documented in [phase two](ingestion-v2-phase-two.md).

## Reproduction and results

Backend tests ran on the bare metal using the existing `dentro-documents:50f11e5` image, two CPU cores and 4 GiB RAM, without GPU devices. PostgreSQL tests use disposable schemas on PostgreSQL 16; SQLite tests use temporary files. Test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0` did not alter production storage limits.

With `PYTHONPATH=backend:backend/tests` and an isolated `DENTRO_TEST_DATABASE_URL`, run:

```sh
python -m unittest \
  test_ingestion_event_scope_resolution test_ingestion_role_facts \
  test_ingestion_phase_three_workflow.WorkflowSqliteTest.test_ordered_publications_partial_and_global_homologation \
  test_ingestion_phase_three_workflow.WorkflowPostgresTest.test_ordered_publications_partial_and_global_homologation \
  test_ingestion_events test_ingestion_lifecycle test_ingestion_publication \
  test_ingestion_linked_act_verification test_ingestion_integrated_release \
  test_ingestion_downloads.IngestionDownloadsTest \
  test_ingestion_downloads.IngestionDownloadsPostgresTest -q
```

Final output:

```text
Ran 100 tests in 96.875s

OK
```

Additional fact-policy and original archived PDF checks:

```sh
python -m unittest test_ingestion_facts test_ingestion_fact_refresh \
  test_ingestion_cefet_e2e.CefetEndToEndTest.test_official_edition_reaches_discovery_api_with_cited_it_role \
  test_ingestion_cefet_e2e.CefetEndToEndPostgresTest.test_official_edition_reaches_discovery_api_with_cited_it_role -q
```

```text
Ran 37 tests in 104.345s

OK
```

All eight staged product/test files were compared byte-for-byte with the isolated test snapshot.

Final review tightened scope matching further: a role list cannot be resolved just because its last title is known, even when the preceding unknown title omits the word `cargo`. The scope/role tests and the complete timeline on both databases were rerun after that restriction:

```text
Ran 21 tests in 13.539s

OK
```

The unchanged frontend was tested from that same snapshot using its existing dependencies:

```sh
npm test
npm run build
./node_modules/.bin/tsc --noEmit
```

```text
# tests 78
# pass 78
# fail 0
# skipped 0
✓ built in 114ms
```

TypeScript exited with status 0. The final browser session reported no console errors. It used a separate frontend on localhost port 5181 and a loopback-only API tunnel on port 18744; the user's port 5179 was untouched. `tools/ingestion_workflow_fixture.py` reproduces the disposable browser API with synthetic publisher and model boundaries. It refuses an external `DATABASE_URL`; its default listener is loopback.

The temporary browser tab, frontend, tunnel and API were stopped after validation. The isolated database was returned to its original stopped state. Read-only verification confirmed the production API was still running from `/home/iaia/dentro-releases/50f11e5-20261105T222243Z`.

## Completion boundary

The account-to-ingestion-to-catalog-to-chat workflow was validated in isolation, and the discovered cross-document scope defect was fixed. No production deployment, GPU/model benchmark, complete official-source inventory, nationwide coverage certification or controlled production v2 cutover is claimed by this phase.
