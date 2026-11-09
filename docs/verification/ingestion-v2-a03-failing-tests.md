# A03 historical test-failure investigation

2026-11-09. Base `5f064e9`; isolated worktree, SQLite and isolated PostgreSQL; no live data or GPU. This concerns test contracts, not a deployment or a fix for dense gazette-page fallback.

The two table tests were written when native text outranked layout. Commit `44f8484` deliberately changed the preferred accepted fact source to layout so structured vacancy tables can be read correctly. The tests now exercise fallback to native after layout loses acceptance, including the eight-row projection boundary. A new regression proves an accepted layout remains preferred if native becomes accepted later. This does not change the extraction order: native text remains the initial extraction step.

The archived institutional-menu fixture expected an unproven listing to remain `ready`. Current pagination logic intentionally records its 72 records while blocking the listing with `pagination_unproven`, so the test now asserts that explicit state and reason. Its downstream linked-act replay still verifies candidate admission, fetch authorization, repeated observation and stale/withdrawn proof paths. This is an archived fixture, not proof a live source is fully covered.

Prepared image `dentro-ingestion-v2:test`, existing isolated PostgreSQL, test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`:

```text
python -m unittest test_ingestion_table_continuation test_ingestion_linked_act_preview -q
Ran 48 tests in 122.525s

OK (skipped=6)
```

The six skips are three optional original-PDF/layout tests inherited by both SQLite and PostgreSQL test classes, because their explicitly requested original PDF/layout fixture settings were not supplied. The suite nevertheless exercises the archived menu and linked-act paths without claiming original-PDF rendering. Before changes the same two modules reported `Ran 46 tests`, `FAILED (failures=14, errors=2, skipped=6)`; the inherited menu assertion caused repeated failures. No application code was modified. Alternative: make unproven pagination appear ready or prefer native over accepted layout. Rejected because those choices would conceal incomplete coverage or discard table structure.
