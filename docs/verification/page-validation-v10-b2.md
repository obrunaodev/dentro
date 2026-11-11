# V10-B2 — Bounded monthly traversal

**B2 is implemented and locally verified, not deployed.** Monthly sources traverse only their frozen requested interval, checkpoint each completed page/month and resume without refetching previously committed months. The real captured calendar can now prove completion of its month before advancing. Multiline act boundaries and annex ownership remain the separate B3/B4 gates; no real source is enabled or counted as covered here.

Started 2026-11-10 at 20:57:48 -03, with a 21:42:48 -03 deadline. Work is isolated in `/private/tmp/dentro-page-validation-v10-b2`, branch `codex/page-validation-v10-b2`, based on B1 `e749db7`. Earlier evidence receipts, specifications and the main workspace's drafts remain unchanged.

Verification completed at 21:20:46 -03, within the 45-minute limit.

## Implemented behavior

### Frozen monthly cursor and request binding

- `date_partition: month` is supported for typed listings.
- A persisted `publication_month` uses canonical `YYYY-MM-01` and must intersect the frozen `start_date`/`end_date` interval. Invalid, inverted, noncanonical and over-five-year windows fail before collection. The five-year bound comes from the existing `CATALOG_YEARS` policy; no publisher/year/location is embedded in production logic.
- The first and last months may be partial. Request-date bounds are clipped to the requested interval, and records outside that interval are not retained for discovery/admission. Full raw month counts and identities remain available in enumeration receipts.
- Every returned dated record must actually belong to the requested month. Missing dates and responses for a different month fail rather than disappearing under a filter.
- Month/year rollover uses calendar arithmetic, including leap-year February. A five-year inclusive date interval intersects at most 61 calendar months.
- Monthly requests must genuinely bind their current period. The validator reads actual rendered URL/query/POST-body values; fixed requests, escaped placeholder text, placeholders in dictionary keys, unused GET bodies and user-agent text cannot fake a month binding.

Available request fields:

| Field | Meaning |
| --- | --- |
| `publication_month` | Canonical first day of the requested month |
| `publication_year` | Numeric year as a template value |
| `publication_month_number` | Numeric month without padding |
| `publication_month_padded` | Two-digit month |
| `partition_from_date` / `partition_to_date` | Full calendar-month bounds |
| `from_date` / `to_date` | Month bounds clipped to the frozen requested window |

The date values also expose the existing `_br` and `_dmy` formatting conventions. Request templating remains the existing non-executable declarative mechanism.

### Continuations, retries and duplicate suppression

The collector exhausts a month's verified pagination before advancing. The following month resets page position, next-link/cursor values, prior digest and per-month pagination proof. A month with unproven exhaustion remains pending; the cursor cannot skip it.

Cycle detection and advertised totals are scoped to the month. Within a monthly POST listing, request identity includes the rendered request URL and POST body, so different pages on the same endpoint are distinguishable. Repeated response bytes still cause `publisher_pagination_cycle` and block completion. Daily and unpartitioned listing behavior remains compatible.

Cursor progress, record retention and queue acknowledgement use the existing fenced transaction. A failed checkpoint, expired lease or changed source ownership cannot commit month advancement. A failed pre-commit fetch may be repeated during recovery; previously committed months are not repeated within the same sweep. A new explicit refresh remains a new sweep under the existing generation rules.

The existing coverage/identity audit now reconstructs the same normalized first monthly cursor as the collector. It checks the connected receipt chain rather than treating the last successful month as proof that previous months were visited.

Persistence remains in the existing tables:

- `ingestion_listing_requests.cursor`: the durable current month/page.
- `worker_jobs`: the existing lease, attempts and continuation.
- `source_runs` and `ingestion_coverage_pages`: archived page/month evidence and continuation.
- `discovery_records`: only the retained in-window records, using existing shared record identities.

No schema migration or new queue service is required.

### Complete-calendar evidence

A calendar's table being present does not prove that every publication was seen. Optional, configured `month_calendar` evidence now requires:

1. Exactly one observed literal month and year matching the requested period.
2. A uniquely scoped visible calendar with every day of that month exactly once.
3. Every visible publication cell represented by a parsed, dated record.
4. No ambiguous multiple-link day, unsupported linked day, conflicting date or unconsumed pagination continuation.

Truncated calendars, repeated/missing days, wrong/ambiguous period markers and unrepresented publication cells are rejected. Other monthly APIs continue to use their existing explicit-end or reconciled-total evidence; calendar mode is not imposed on them.

A complete calendar can also prove an empty month. The typed parser returns unknown exhaustion for its zero records until the transport verifies the period and full day grid. An absent/truncated calendar or an error page cannot become a verified empty month. Ordinary non-calendar empty-listing checks remain unchanged.

The calendar verifier stays a linear evidence check with one completion return after all period/grid/link checks. Its configured selectors and literal marker patterns contain publisher details; the implementation contains none. Its summary is retained as `calendar_evidence` beside the archived response digest and request cursor.

## Original-source replay

`page-validation-v10-b2-reader.json` pins the previous B1 recipe's SHA-256 and supplies a disabled monthly overlay. The original B/B1 evidence files remain unchanged.

The normal crawler transport replay requests September 2025 exactly once, reads all 30 calendar day cells and all 22 literal PDF links, and advances to October only after proving September complete. With a requested start of September 9, the raw receipt keeps all 22 identities but only 16 in-window publication records reach discovery output. Overall listing completion remains false because October has not been processed in that replay.

A separate single live public search request verified that templated JSON string values (`mes: "9"`, `ano: "2025"`) return the same captured calendar bytes as B's original form/numeric JSON requests:

```text
8413 bytes
99742114ecc690b775453a1ed751036e9fdb1eb177ff7c1dd2eebbd8b2b012cf
```

The source URL, control selectors and literal patterns exist only in the recipe/evidence data. This is not a live five-year crawl or an approval of an unknown calendar protocol. Unsupported multiple-edition/day mechanisms remain visible and block that month rather than being silently omitted.

The real-source overlay keeps `reader_ready`, `source_cutover_allowed` and `counts_as_covered` false. Source qualification and production activation remain later gates. This backend capability adds no browser configuration screen.

## Regression validation

Runtime: existing `dentro-ingestion-v2-cpu:test`, bounded to two CPU cores and 3 GiB RAM for the combined run; disposable local PostgreSQL 16; read-only mounts of the worktree and original source captures. No packages/images/models were installed or built. No GPU or bare-metal service was used.

Combined command:

```text
python -m unittest test_monthly_traversal test_page_validation_official_recipe test_literal_event_links test_ingestion_registry test_ingestion_listing_evidence test_ingestion_listing_redirects test_collection_progress -q
```

Actual result with PostgreSQL and the original-source evidence environment supplied:

```text
Ran 132 tests in 42.250s

OK (expected failures=3)
```

No database variants or private-original evidence checks skipped in that run. The three expected failures are the existing multiline/annex assertions, not monthly traversal failures.

The tests include:

- Full five-year sweeps: 61 unique month requests, both through the collector and the real queued listing workflow.
- A complete, connected 61-month coverage chain and unique retained records on SQLite and PostgreSQL.
- Real checkpoint failure followed by repository restart, with the same uncommitted month retried and no duplicate records.
- Expired lease and source-ownership change after fetch: no retained records or month progress.
- December/January rollover, leap February, partial boundary months, invalid/outside windows and over-five-year rejection.
- Within-month POST pagination on a shared endpoint, fresh per-month totals/cycle evidence and page reset.
- Actual original-calendar transport, period/grid/publication proof and in-window filtering.
- Rejection of incomplete/wrong/ambiguous calendars and linked cells the reader cannot account for.
- Complete empty-calendar months, with rejection of truncated, wrong-period and error-page substitutes.
- Ordinary typed listing, registry, redirect and collection-progress compatibility.

Final pagination/compatibility checks after retaining the original unpartitioned helper contract:

```text
python -m unittest test_monthly_traversal.MonthlyTraversalTest test_ingestion_listing_evidence.PaginationEvidenceTest -q

Ran 28 tests in 0.227s

OK
```

Two added targeted checks also verified that different POST page values cannot hide repeated response bodies, and that a publisher claiming date-range filtering must honor the clipped bounds:

```text
Ran 2 tests in 0.038s

OK
```

Compilation, JSON parsing and `git diff --check` pass. B1's independently reproduced regional API baseline failures were outside this scoped run; no full-repository-green claim is made and no unrelated repair is included.

## Alternative considered

The strongest smaller alternative was to reuse the daily cursor while requesting the same monthly endpoint once per day. It would duplicate work and misapply exact-day checks. An explicit month cursor plus verified month exhaustion preserves correctness while reducing a five-year calendar sweep to at most 61 monthly requests before publisher-specific within-month pagination/retries.

## Files

- `backend/collectors/date_partitions.py`: canonical bounded month cursors, templates, advancement and dated record clipping.
- `backend/collectors/month_calendar.py`: configured complete-calendar evidence.
- `backend/collectors/listing_records.py`: zero-row calendars remain unverified until their transport evidence check.
- `backend/collectors/source_config.py`: monthly protocol and actual period-binding validation.
- `backend/collectors/protocols.py`: monthly request context and date formatting.
- `backend/collectors/sources.py`: per-month progression, rendered request identity, calendar receipts and in-window discovery.
- `backend/collectors/pagination_evidence.py`: per-partition totals/cycles and date-filter agreement.
- `backend/app/ingestion_registry.py`: monthly coverage-chain and identity-audit entry cursor.
- `backend/tests/test_monthly_traversal.py`: boundary, retry, database and calendar regressions.
- `backend/tests/test_page_validation_official_recipe.py`: passing bounded-month request and original-calendar continuation checks.
- `docs/verification/page-validation-v10-b2-reader.json`: disabled, pinned monthly recipe overlay.
- This report.
