# V02 — PostgreSQL application verification

Date: 2026-11-10. Base: `cd2096a`. This receipt and the PostgreSQL regression cases are the only changes. Work began 13:22 -03 and finished within the 45-minute limit. The other drafts and production services were not modified.

The same storage regression cases now run against the application's actual PostgreSQL `Connection` adapter using psycopg, as well as SQLite. An isolated PostgreSQL 16 container and the existing `dentro-ingestion-v2-cpu:test` image were placed on a temporary Docker network without published ports. The PostgreSQL container was stopped and the network removed after the test; no new package was installed.

Command inside the CPU container: `PYTHONPATH=backend DENTRO_TEST_DATABASE_URL=<isolated-postgres> python -m unittest discover -s backend/tests -p test_page_validation_store.py -v`.

```text
Ran 12 tests in 0.458s

OK
```

The PostgreSQL cases cover duplicate decision insertion and conflicting result rejection, foreign-key page binding, exact-policy and four-state resolution, policy history, additive migration twice with a legacy row, and input validation. This closes the previously unverified PostgreSQL application-level cases for V02. The versioned schema remains additive and existing consumers remain unchanged. No deployment occurred.

Remaining integration limitations are unchanged: storage functions are not an authorization boundary; role separation, trusted worker admission, dependency provenance and binding, selection updates, fencing and invalidation are later-phase work. The current canonical payload rejects floats even though OCR confidence can be numeric; the content encoding contract must be resolved before integrating real extraction output. Tests use autocommit for isolated per-case assertions and do not replace V04's concurrent transaction, role or crash tests.

Strongest alternative: treat the earlier SQL-only `psql` check as sufficient. Rejected because it did not run the Python adapter, placeholder conversion or store/resolver behavior against PostgreSQL.
