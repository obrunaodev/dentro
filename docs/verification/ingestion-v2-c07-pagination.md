# C07: scoped listing pagination and archive evidence

Starting commit: `5439461`. Work is isolated in `codex/coverage-c07`. No production data, route, image, service or schema was changed. The unrelated drafts in the main worktree were not touched.

## Behavior and migration

The typed card reader can discover a uniquely named pagination navigation and a literal next-link marker. Declarative readers can additionally specify a scoped disabled-next terminal and a publisher total with an exact text label. A missing navigation control alone is not terminal proof. Links remain constrained to the authorized publisher namespace.

Continuation evidence retains the actual publisher row count before configured filtering, observed retained-record date bounds, prior response and URL hashes, and the publisher total for the current partition. A repeated page or URL, changed total, contradictory terminal total, ignored configured date filter or exhausted evidence budget blocks the source with a specific reason. Failed requests retain the cursor. Ordinary refreshes do not reset an unfinished historical cursor.

Before a completed chain is certified, the ingestion transaction walks the exact stored coverage chain and checks per-page record identities. Duplicate records, missing historical identity evidence and the bounded 100,000-identity limit prevent a completion claim. For an older cursor without the required prefix evidence, the worker records a one-time replay of the same frozen window while retaining previously discovered records. No schema migration is required; the new evidence is stored in existing JSON receipts and request payloads.

## Official archive evidence

The independent, read-only ALMG check on 2026-11-07 followed the official [Edital 1/2022 document archive](https://www.almg.gov.br/transparencia/concursos-publicos/editais/edital-1-2022/) from page 1 to its disabled-next terminal. It observed 48 pages, 236 raw rows and 236 distinct record identities, matching the advertised total. Retained dates ranged from 2022-07-06 to 2026-10-27. The [canary receipt](ingestion-v2-c07-almg-canary.json) records each page URL, hash, count and continuation. The canary ran a direct read-only parser and did not activate an ingestion route or write to the Dentro database. Only pages 3, 4 and 48 are retained as full HTML fixtures; the other 45 response bodies were not archived by this canary.

This verifies one competition's document archive at the observation time, not 236 competitions, an institutional inventory, or nationwide five-year coverage. `historical_coverage_verified` remains false; publisher-side omissions or later changes cannot be ruled out from a single traversal. The IFMG C06 fixture still does not prove its own archive exhaustion or downstream document ownership.

The HTML fixture checks the intermediate page chain, date parsing, literal total and disabled terminal separately. Unrelated navigation and off-namespace continuation links do not grant authority. Test-only ALMG and IFMG URLs and selectors do not add publisher-specific application branches.

## Design alternative

Estimating consumed rows from `page_number * page_size`, or trusting a missing next link as the end, was rejected: short, repeated or filtered pages can otherwise be declared complete while records remain unseen. The evidence transition stays in one function because the count, cursor history and date bounds must be advanced together.

## Verification and status

The affected suite ran in the existing `dentro-runtime:50f11e5` image with a disposable, network-isolated PostgreSQL 16 database; SQLite and PostgreSQL variants ran. The full command selected `test_ingestion_listing_evidence`, `test_ingestion_institution_card_reader`, `test_ingestion_listing_redirects`, `test_ingestion_listing`, `test_ingestion_institution_acquisition`, `test_ingestion_institution_menus`, `test_ingestion_institution_sections`, `test_ingestion_institution_hierarchy` and `test_ingestion_dead_listing_recovery`:

```text
Ran 180 tests in 253.763s

OK
```

That run preceded the final spreadsheet-specific identity-count adjustment. The final code and new workbook regression were then checked on both backends with `python -m unittest test_ingestion_listing_evidence`:

```text
Ran 39 tests in 46.634s

OK
```

The 100,000-identity safety-bound regression was added afterward and ran locally:

```text
Ran 1 test in 0.035s

OK
```

The earlier broad runs initially failed because the isolated test copy omitted repository-level fixtures; those were included in the passing runs. One intermediate test exposed a variable-name collision, which was corrected before both passing runs. The live ALMG receipt was also checked independently: `ALMG canary receipt: 48 pages, 236 rows, chain reconciled`.

Implemented and tested: yes, in the isolated branch. Application image built: no. Deployed or activated: no. Browser interface: no C07-specific interface; the reason is retained in backend listing and coverage records. C08 is the next task: connecting a Diário Oficial act to its institution. Source configuration, live ingestion and the release/rollback gates remain separate from this result.
