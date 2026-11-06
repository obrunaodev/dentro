# C02 — protocol-aware health check progress

Starting commit: `7a7fffc`. Work was performed in an isolated worktree; the shared drafts were not modified.

The original health worker fetched the bare registry URL. Two synthetic regression tests reproduced a parameterized JSON endpoint being reported unavailable and an HTML error response from a JSON endpoint being reported reachable. Both originally failed.

The change builds an initial bounded request using the existing source definition, search cursor and public-session transport. JSON responses must match the configured listing parser. Recognizable HTML error titles are rejected. Receipts distinguish HTTP transport from protocol outcome and explicitly do not certify historical coverage. Missing definitions and adapters without this health probe remain unconfigured with a reason. Existing revision and lease guards remain in use.

Verification used the existing `dentro-ingestion-v2:test` image and an isolated `postgres:16-alpine` container. The focused SQLite tests and the PostgreSQL stale-lease regression completed with:

```
Ran 10 tests in 3.730s

OK
```

The ten named tests are `DurableWorkerTest.test_coverage_uses_configured_json_request_and_does_not_claim_coverage`, `test_coverage_json_error_page_is_not_reachable`, `test_coverage_verification_archives_evidence_and_does_not_approve_discovered_channels`, `test_coverage_network_failure_is_persisted_and_scheduled_for_recheck`, `test_coverage_http_failures_remain_explicit_and_do_not_expose_urls`, `test_coverage_without_recipe_is_unconfigured_without_fetch`, `test_coverage_rejects_http_200_error_title`, `test_coverage_timeout_remains_a_failure`, `test_coverage_does_not_write_over_new_source_revision`, and `PlatformPostgresTest.test_coverage_configured_request_and_stale_lease_on_postgres`. These are synthetic fixtures, not live-source evidence. `git diff --check` passed. No migration, image build, deployment or activation was performed.

At this checkpoint C02 still lacked form and spreadsheet probes and HTML error detection was limited to titles.

## C02 follow-up — form, spreadsheet and HTML checks

Starting commit: `986d307`. The existing form collector's bounded search was reused with a non-retaining transport: at most the initial form request and one search submission, each with a 15-second deadline. The health check does not request a publication or archive form responses, which can contain session state. A successful submission must retain the configured search field values. Health requests use a transient cookie jar to avoid persisting query credentials in the HTTP cache. Spreadsheet checks validate the configured worksheet, header and row mapping using the existing bounded XLSX parser. HTML checks inspect recognizable error titles, headings, short body messages and challenge markers; a CAPTCHA widget alongside substantial public content is not by itself treated as a blocked page.

The two original fixture failures and a heading-only HTML error were reproduced first:

```
Ran 3 tests in 0.935s

FAILED (failures=3)
```

The final command ran the affected worker and discovery suites, existing form and spreadsheet collector tests, and two PostgreSQL tests against an isolated `postgres:16-alpine` instance:

```
docker run --rm -v /tmp/dentro-c02-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e DENTRO_TEST_DATABASE_URL=<isolated-test-database-url> dentro-ingestion-v2:test \
  python -m unittest test_durable_workers test_source_discovery \
  tests.test_form_protocol tests.test_spreadsheet_sources \
  test_platform_postgres.PlatformPostgresTest.test_coverage_configured_request_and_stale_lease_on_postgres \
  test_platform_postgres.PlatformPostgresTest.test_coverage_form_and_spreadsheet_on_postgres

Ran 80 tests in 27.606s

OK
```

`<isolated-test-database-url>` replaces the disposable local database connection string; the actual command used that test database. All source responses in these checks were fixtures. PostgreSQL actually ran; it was not skipped.

- SRC-06: `test_coverage_without_recipe_is_unconfigured_without_fetch` covers the health worker's unconfigured outcome, and `test_coverage_verification_archives_evidence_and_does_not_approve_discovered_channels` checks that a successful probe does not change reader validation. The full browser acceptance is outside this task and remains unproven.
- ENUM-04: `test_coverage_form_rejects_ignored_search_and_http_200_error`, `test_coverage_json_error_page_is_not_reachable`, `test_coverage_html_errors_and_legitimate_pages`, and the configured JSON, form and spreadsheet tests verify that a health check neither accepts these error fixtures nor certifies historical enumeration. This does not establish complete period enumeration.
- MIG-06: HTTP 401/403 and timeout tests retain explicit failures; PostgreSQL lease and SQLite revision tests prevent stale writes. Browser presentation and the complete mixed-state scenario remain unproven and are assigned to C16.
- Secret handling: `test_coverage_form_probe_submits_configured_search_without_archiving_secrets`, `test_coverage_form_http_failure_preserves_code_without_secrets`, and the PostgreSQL form test check that session values and request errors are not placed in health receipts or retained form archives.

**Implemented and tested:** bounded health checks for the four configured adapters and recognition of the tested error-page patterns. Error detection cannot identify every possible custom 200-status error page; unknown pages require a validated reader and cannot establish enumeration coverage. **Not built, deployed or activated.** No migration or production mutation was performed. C03 is the next ordered remediation task. Suppressing HTTP 400/401 was rejected because it would conceal real authorization and request failures.
