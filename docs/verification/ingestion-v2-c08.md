# C08: gazette-to-institution follow-up

## Status

**Partial: the real IFMG end-to-end acceptance is not yet satisfied.** The implementation and tests are in the C08 branch; this receipt does not claim production deployment or nationwide coverage.

Starting commit: `688c27b` (`codex/coverage-c07`). The ending commit is the commit containing this receipt.

## Observed failure and archived evidence

The original production workspace `discovered-1e526fe750bad59536e688f2` had an incomplete institution label and no parsed notice number. Its retained observation `2911906`, read in a read-only transaction, contains the full DOU hierarchy and a document archive reference. Its public title, date, excerpt, institution and URL are retained in `backend/tests/fixtures/ifmg-2026-dou-observation.json`; its excerpt contains HTML search-highlight tags. The archived article is `backend/tests/fixtures/ifmg-2026-dou-opening.html`, SHA-256 `b0d79a77a76511d6eb2d91b6e3f7984b44243693ae40be8a34c7cce7246e43d7`.

The publication is the [DOU article](https://www.in.gov.br/web/dou/-/edital-n-1.077-de-6-de-outubro-de-2026-737184646). Its bounded article body identifies the employer and expressly gives the competition portal. A previously saved institution listing and detail are `backend/tests/fixtures/ifmg-2026-official-directory.html` and `ifmg-2026-official-contest.html`.

The independently published [CONARQ institution-directory detail](https://www.gov.br/conarq/pt-br/servicos-1/consulta-as-entidades-custodiadoras-de-acervos-arquivisticos-cadastradas/entidades-custodiadoras-no-estado-de-minas-gerais/instituto-federal-de-educacao-ciencia-e-tecnologia-de-minas-gerais) identifies the same institution and its main institutional website. Its captured bytes are `backend/tests/fixtures/ifmg-2026-conarq-directory.html`, SHA-256 `5acf3d65eb6f4fcc8aef8a1251836ba7f4e933e64861d555f91fc30d139baf26`. This evidence was inspected independently; it was **not** automatically ingested as an approved directory record in the test.

The official DOU web endpoint returned an empty response from both the local machine and bare metal during this work. The article fixture came from Dentro's previously retained archive, not from a fresh successful download.

## Implemented

- A configured individual gazette HTML publication is admitted as an article rather than sent to PDF edition indexing. Its exact observed URL is an owned resource only while its gazette authority, record revision, body selector and route remain valid.
- Search-result HTML highlight tags are removed for admission decisions while the original excerpt and its evidence remain unchanged.
- A mapped official hierarchy may identify its final institution, and comma/period formatting differences no longer prevent an otherwise exact indexed name match. A one-word issuer remains unresolved; the code does not expand acronyms or construct domains.
- The existing bounded issuer refresh requests current and historical listings for matching, selected, verified institution channels. It queues due, geographically matching existing directory targets when the issuer is unknown and retains an explicit follow-up result in `ingestion_issuer_followups`.
- A verified issuer's downloaded, digest-checked article can yield up to four literal HTTPS competition-site leads from bounded relevant paragraphs. Social platforms are excluded. A lead creates pending research, not publisher authority; it is protected from model-only approval and is rechecked before its discovery job researches the site.
- Existing edition identity and `workspace_record_links` retain the relationship when an institution listing independently provides the same verified employer and notice number. Equal numbers belonging to distinct issuers do not merge in the fixture.

The follow-up result is available in the authenticated `GET /api/discoveries/{identity}` response as `issuer_followups`; there is no browser interface for it in this change. The `reason` and `literal_site_reason` fields explain whether directory discovery, source selection, source route/reader readiness, or article evidence is missing. `literal_site_leads` describes candidate URLs and their authority status. The existing workers handle queued discovery; no user-provided URL is required for the retained lead.

## Remaining C08 gate

The real end-to-end case still requires an operational independently verified directory path and a verified competition-site channel for the same institution. The current CONARQ detail is evidence for the institution's main website, but the existing typed directory workflow has not been shown to import that detail as an institution authority and prove the separate competition portal. The actual competition portal uses an abbreviated institution label that differs from the DOU's full legal name; safe, evidence-backed alias handling is also not proven for that real path. New institution channels additionally require a validated reader and an activated v2 route.

The IFMG regression uses the archived original article and actual CONARQ page, but the verified institution registry entry and directory/listing setup are fixture-generated. The separate same-edition integration test also uses a synthetic institution listing. These tests establish the individual mechanisms, **not** automatic completion of the actual directory → competition listing → same edition chain. C10 must separately repair the existing legacy workspace; this change does not silently rewrite it.

An alternative was to trust every URL in a gazette article or automatically promote a model's assessment to institution authority. It was rejected because an article can link a banca or another publisher that hosts many unrelated concursos. A literal lead alone is not independent proof that the whole site belongs to the employer.

## Verification

Tests ran in a disposable CPU-only container against both SQLite and a separate disposable PostgreSQL 16 container. The production database was not the test database. The final code run used `python -m unittest test_ingestion_issuer_followup`:

```text
Ran 24 tests in 35.056s

OK
```

The preceding targeted run used `python -m unittest test_ingestion_issuer_followup test_ingestion_admission test_source_discovery`:

```text
Ran 97 tests in 118.081s

OK
```

Before the final hardening, the broader regression run used `python -m unittest test_ingestion_issuer_followup test_ingestion_employers test_ingestion_gazette test_ingestion_admission test_ingestion_html test_ingestion_edition_acquisition test_ingestion_directory test_ingestion_institution_card_reader`:

```text
Ran 191 tests in 277.132s

OK
```

The saved fixtures and synthetic registry setup are replay evidence, not a live coverage measurement. No application image was built, deployed or activated.

## Migration and operations

Schema version 41 adds `ingestion_issuer_followups`, its workspace lookup index, and a punctuation-insensitive index on the existing employer-name index. These changes are additive. The table stores source/record revision, workspace, result and update time; it does not itself make a catalog entry public. Neither production schema nor workers were modified during this task. No GPU was used.

## Files

- Follow-up and provenance: `backend/app/ingestion_issuer_followup.py`, `ingestion_issuer_links.py`, `ingestion_issuer_refresh.py`, `ingestion_employers.py`.
- Processing and API: `backend/app/ingestion_admission.py`, `ingestion_candidate_jobs.py`, `ingestion_inventory.py`, `ingestion_permissions.py`, `ingestion_schema.py`, `dispatcher.py`, `source_agent.py`, `source_discovery.py`, `workspace_views.py`.
- Tests and fixtures: `backend/tests/test_ingestion_issuer_followup.py`, `backend/tests/fixtures/ifmg-2026-dou-observation.json`, `ifmg-2026-dou-opening.html`, `ifmg-2026-conarq-directory.html`, `.gitattributes` (preserves the original fixture bytes).
- Receipt: `docs/verification/ingestion-v2-c08.md`.
