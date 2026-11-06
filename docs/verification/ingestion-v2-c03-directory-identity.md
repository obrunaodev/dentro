# C03 — scoped institution directory details

Starting commit: `2d53149` (isolated C03 worktree based on the completed C02 branch). The shared main worktree and its unrelated drafts were not modified.

## Reproduction and change

Synthetic directory detail pages identified an institution in a heading and linked its website using the ordinary label `Site institucional`. The old reader rejected them because the listing label lacked a parenthesized acronym. The focused reproducer failed with `ValueError: Directory detail lacks a literal institution acronym` before the change.

An official directory may now opt into a declarative `detail_reader` containing `scope_tag`, `scope_class`, `identity_tag`, and `website_label`. The reader requires one matching section, one matching institution identity and exactly one distinct eligible website with the declared label. Navigation, footer, aside, scripts, social URLs and links outside the scope do not establish the website. Missing, conflicting or ambiguous evidence fails closed and remains pending. Directory-detail evidence retains the archived bytes hash, URL, reader configuration, observed identity and selected website. Existing geographic checks, stable candidate identity and pending authority status remain in place. Directories without the new reader keep their existing behavior; incomplete scans keep their current cursor version.

A synthetic directory replay confirms one failed detail does not stop a later valid entry, repeat scans reuse the candidate, and detail evidence remains archived. The same candidate/idempotence path executes against PostgreSQL.

The existing CNJ directory responded HTTP 200 from the bare metal during a read-only probe. Its sampled TRF1 detail uses a different layout and literal URL link; the new reader was not assigned to it. No production source definition was changed, and no real publisher is claimed to use the new configuration yet. A verified publisher-specific data recipe is needed before this reader changes live coverage; the implementation contains no institution-specific branch.

## Verification

The command below ran against the existing `dentro-ingestion-v2:test` image and a disposable `postgres:16-alpine` database. `<isolated-test-database-url>` replaces the temporary database connection string; PostgreSQL tests actually ran, without skips.

```
docker run --rm -v /tmp/dentro-c03-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e DENTRO_TEST_DATABASE_URL=<isolated-test-database-url> dentro-ingestion-v2:test \
  python -m unittest test_institution_inventory test_source_discovery \
  test_ingestion_directory test_ingestion_authority \
  test_platform_postgres.PlatformPostgresTest.test_configured_directory_detail_is_idempotent_on_postgres

Ran 91 tests in 36.491s

OK
```

SRC-03: `test_configured_detail_accepts_explicit_site_with_matching_identity`, `test_configured_detail_rejects_conflict_social_and_ambiguous_links`, and `test_configured_directory_is_idempotent_and_bad_detail_does_not_hide_later_entry` cover renamed fixtures, scoped identity, rejected unrelated/footer/social links, ambiguity, continued processing and stable IDs. `test_configured_directory_detail_is_idempotent_on_postgres` covers the affected database path. Existing municipality identity tests remain in the same suite.

SRC-04 and SRC-05: the existing directory and authority suites ran on SQLite and PostgreSQL and passed; the legacy candidate produced by this new reader remains pending, so its deterministic handoff to v2 authority is not established by C03 and belongs to C04. The full independent SRC-03–05 acceptance contract is not asserted from these fixtures alone.

Implemented/tested locally. No application image built, deployment, activation, production write or migration performed. No real-site coverage increase is claimed. The alternative of accepting every external anchor was rejected because it would admit unrelated navigation and social links.
