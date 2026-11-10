# V10-B1 — Configured literal calendar download links

**B1 is implemented and locally verified. It is not deployed.** The captured official calendar now yields 22 distinct official PDF URLs with their edition dates through the normal crawler listing transport. V10-B as a whole remains incomplete: monthly traversal (B2), multiline boundaries (B3) and annex ownership (B4) remain open.

Started 2026-11-10 at 20:46:44 -03; deadline 21:31:44 -03. Changes are isolated on `codex/page-validation-v10-b1`, based on `3df6e0c`. The original source-evidence manifest and B receipt remain unchanged. No GPU, service, database, dependency or production configuration changed.

Verification completed at 20:56:12 -03, inside the 45-minute limit.

## Implemented contract

A typed `record_reader` can opt into `literal_link` configuration containing:

- `attribute`: the observed event/data attribute holding the callback.
- `function`: one configured simple callback identifier.
- `date_pattern`: an optional bounded source regex with named `year`, `month` and `day` captures.

The actual callback, filename/date pattern and source origins are data. Production code contains no institution, location, organizer, calendar date or callback-name conditional.

The reader accepts exactly one static quoted URL argument, optional surrounding whitespace and an optional final semicolon. It never executes JavaScript. Concatenation, variables, nested calls, escapes, template strings, extra arguments/statements, missing events and ambiguous selected elements are rejected.

The extracted target must be a public HTTPS PDF within the configured publisher host/path/query namespace. This explicit namespace requirement is stricter than the legacy publication reader's external-link discovery allowance: a calendar callback does not independently authorize acquiring another publisher's content.

Only the configured callback target is forwarded in that record's `observed_links`. A placeholder, social-media URL or unrelated navigation `href` on the same element cannot become an extra download candidate. Ordinary readers retain their existing href/attachment behavior.

When a URL date mapping is configured, exactly one match and a real calendar date are required. The URL argument, raw callback, callback/attribute names and matched date literal/pattern are retained in `field_evidence`. If a visible publication date is also provided, the dates must agree. A literal publication requires a valid observed date mapping; explicitly typed attachments can be undated. No filename or date is manufactured from the request period.

Record construction keeps the target, date agreement and evidence check before identity generation so a conflicting date cannot be retained under a misleading record key. The existing record builder remains one coherent construction step rather than splitting it solely to reduce line count.

## Official captured-source result

The original `page-validation-v10-b-source-manifest.json` remains the immutable evidence snapshot. A new `page-validation-v10-b1-reader.json` supplies the B1 reader overlay and pins the original manifest's SHA-256.

The original calendar regression now genuinely passes, without `expectedFailure`:

- Exactly 22 records, 22 distinct PDF URLs and 22 distinct record identities.
- Exact URL set equality with the callback literals present in the captured publisher response.
- Correct edition date for the original September 9 PDF; every record is dated in the observed month.
- The original callback and date evidence remain attached to each parsed record.
- The production `collectors.sources._listing_page` route sends the existing verified JSON POST and performs exactly one network-boundary fetch in the replay. It returns the same 22 observed URLs without extra navigation/file fetches.

This is an offline replay of the original HTTP bytes with only `collectors.sources.fetch` replaced at the network boundary. No parser or configuration validator is mocked. It does not claim to have downloaded all 22 PDFs or qualified a live source.

The overlay keeps `reader_ready`, `source_cutover_allowed` and `counts_as_covered` false. The crawler reports unknown enumeration completion because a single month is not a complete historical sweep. B2 and the remaining recipe gates must pass before B5 qualifies the source through the normal workflow. Unknown callbacks are not automatically configured by this decoder; its explicit recipe comes from publisher evidence/configuration.

## Validation

Existing image: `dentro-ingestion-v2-cpu:test`, bounded to two CPU cores and 2 GiB RAM. Private original captures were mounted read-only for the source-evidence cases. No new packages or images were built.

Focused command:

```text
python -m unittest test_literal_event_links test_page_validation_official_recipe -v
```

Actual result:

```text
Ran 27 tests in 0.288s

OK (expected failures=3)
```

The three remaining expected failures are the pre-existing multiline and two annex ownership release assertions. The calendar assertion is no longer marked as an expected failure. Tests exercise multiple configured callback names, attributes and publishers; static quote forms; leap/invalid/ambiguous dates; visible-date disagreement; hostile/dynamic callbacks; external/private URLs; wrong namespaces; missing/ambiguous elements; oversized events; unrelated href suppression; explicit undated attachments; and ordinary href compatibility.

Scoped listing regression command:

```text
python -m unittest test_literal_event_links test_page_validation_official_recipe test_ingestion_listing_evidence test_ingestion_listing_redirects test_collection_progress -q
```

Actual result:

```text
Ran 89 tests in 13.866s

OK (skipped=23, expected failures=3)
```

The 23 skips are optional PostgreSQL fixture variants because this parser-only run did not provision PostgreSQL. No database implementation or schema changed. Compilation and `git diff --check` pass with no output.

### Unrelated baseline failures retained

The initial expanded run also included `test_regional_collection` and returned:

```text
Ran 102 tests in 24.403s

FAILED (failures=2, errors=9, skipped=23, expected failures=3)
```

Running `test_regional_collection` alone against the unchanged parent `3df6e0c` returned:

```text
Ran 14 tests in 11.657s

FAILED (failures=2, errors=9)
```

The exact set of 11 failing/error case names matches between baseline and B1. The baseline problems are missing imported registry data in regional test setup, catalog/lifecycle expectation mismatches and a profile/chat request returning 409. They were not repaired or hidden by this change. The full repository suite is therefore not claimed green.

## Alternative considered

A browser click worker was the strongest alternative. The observed protocol exposes static URLs, so the configured literal reader reproduces them without browser startup, script execution or GPU work. Browser fallback remains appropriate for protocols that genuinely require execution; this change does not replace it or make broad JavaScript expressions acceptable.

## Files

- `backend/collectors/literal_event_links.py`: finite callback and observed-date parsing/validation.
- `backend/collectors/listing_records.py`: typed-reader configuration, identity/evidence integration and namespace enforcement.
- `backend/tests/test_literal_event_links.py`: general protocol and negative regressions.
- `backend/tests/test_page_validation_official_recipe.py`: passing original-calendar gate and actual listing transport replay; unrelated ownership gates remain visible.
- `docs/verification/page-validation-v10-b1-reader.json`: disabled reader overlay pinned to the original evidence snapshot.
- This receipt.
