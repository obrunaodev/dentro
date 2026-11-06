# Vacancy table diagnostics

Implemented and tested locally; not deployed.

Vacancy parsing now retains a row locator and diagnostic when a recognized vacancy table has an unreadable title/count, oversized field, ambiguous supported columns, excessive header depth or unavailable header text. Independently readable rows remain usable. Existing page-fact persistence stores these diagnostics in `ingestion_page_facts.payload.table_issues`; this change adds no browser recovery interface and does not establish complete role coverage. Parser revision 12 makes existing facts eligible for parsing again without repeating PDF extraction.

The new regressions failed before the change: `Ran 21 tests in 0.009s`, `FAILED (failures=1, errors=3)`. A first local Python invocation lacked the configured import path and failed to import `app`; verification therefore used the existing container runtime.

Final isolated tree: `c6d74c44eda225de3b84974e3ac7a2223b6cb2e1`.

- Existing runtime, SQLite and actual PostgreSQL: `python -m unittest test_ingestion_role_tables test_ingestion_role_facts test_ingestion_fact_refresh`: `Ran 67 tests in 34.002s`, `OK (skipped=2)`.
- The two skipped cases ran separately in the existing Docling CPU image, with network disabled, two CPUs, 4 GiB memory and no GPU: `python -m unittest test_ingestion_role_tables.RealVacancyTableTest`: `Ran 2 tests in 48.448s`, `OK`.
- Docling emitted existing deprecation and sparse-page OCR orientation warnings; the official PDF layout and employment-context assertions passed.

Independent review found no blocker. The strongest alternative was rejecting a whole table whenever one row fails; that would lose valid, independently cited IT roles. Keeping all silent skips was rejected because future completeness decisions could mistake a partially parsed table for a complete inventory.
