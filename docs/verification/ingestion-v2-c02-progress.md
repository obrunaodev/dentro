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

C02 is not yet fully accepted: configured form and spreadsheet health probes need an explicitly bounded implementation or proof from the existing collector, and HTML error detection only recognizes specific error titles. SRC-06, ENUM-04 and MIG-06 browser and complete coverage acceptance remain unproven. The next bounded task is to cover these adapter/error-page limits without invoking a full crawl, then rerun the focused tests. The alternative of suppressing HTTP 400/401 was rejected because it would conceal real failures.
