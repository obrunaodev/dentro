# Preserve verified catalog facts during supplementary work

Implemented and tested locally; not deployed.

The projection previously counted every materialized association against its 128-association fact limit. A real worker fixture admitted, downloaded and materialized 128 supplementary PDFs alongside one already verified opening notice. The catalog changed from active to preliminary despite unchanged core evidence: `Ran 1 test in 8.851s` / `FAILED (failures=1)`.

Filtering only associations without stored facts was insufficient: after the supplementary files completed CPU extraction, their 128 empty fact packets again displaced the core. That extended regression failed in 13.059 seconds. A subsequent mutable-tree check also failed in 13.372 seconds; neither failed run is counted as a passing gate.

The projection now selects current-generation, current-policy domain facts before applying its association and payload read budgets. Nonempty roles, lifecycle events, employment frameworks and an opening-notice assertion contribute; extraction-only progress and empty supplementary packets do not. Every selected association still passes current semantic-generation, official permission, publication-context and continuation-dependency validation. No missing role evidence is treated as proof that IT roles are absent.

The final fixture tests both states: 129 materialized files with only one fact packet, then 129 fact packets after CPU processing. Both retain the verified active registration. It uses actual admission, fetch, materialization, extraction, facts and projection workers; only network I/O is replaced.

Feature-only immutable tree `c1bea8170ec5a0a9c1bd14b001be4e1468f7e882` passed:

```text
python -m unittest test_ingestion_projection test_ingestion_facts test_ingestion_fact_refresh test_ingestion_html -q
Ran 82 tests in 132.830s
OK
```

SQLite and PostgreSQL both executed, with no skips. This is not the full ingestion or backend suite.

The existing limits for more than 128 meaningful fact-bearing associations or more than 250,000 bytes of domain fact packets remain explicit. A separate resumable aggregation design is required for those cases; this change does not raise the limits or claim they are solved. Raising the limits was rejected because irrelevant supplementary progress should not consume an eligibility budget at all.
