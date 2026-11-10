# V02 — Immutable page record storage

Date: 2026-11-10. Base: `63271d3`. Isolated branch: `codex/page-validation-v02`. Work began at 13:14 -03; completed within the 45-minute limit. Result is the commit containing this receipt.

Added additive schema version 47, content-addressed candidate and policy insertion, idempotent decision insertion with conflicting-evaluation rejection, and an exact-policy selection resolver. The schema uses compound foreign keys to tie a decision and selection to the same candidate, physical page, document and policy. Existing readers and writers are unchanged. There is no new worker or public API. No legacy data was bulk migrated. No database privileges or runtime services were changed.

Verification output:

```text
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -p test_page_validation_store.py -v
Ran 6 tests in 0.025s
OK
```

The tests exercise additive migration twice with an existing legacy row, changed candidate text/stage/config, duplicate and conflicting decisions, historical policies, wrong-page foreign keys, separate resolver states, and rejection of direct trust claims and floats in canonical input. `git diff --check` produced no output.

A temporary isolated local PostgreSQL instance was started on a private Unix socket. `psql -X -v ON_ERROR_STOP=1` applied the schema twice to a test database containing a legacy row, inserted a candidate/policy/decision/selection, checked duplicate insertion and caught a wrong-page foreign-key violation. Its final output was `postgres schema checks passed`; the instance was stopped. This verifies SQL constraints only: the PostgreSQL Python repository path was not tested because `psycopg` is unavailable in the local Python environment.

Incomplete gates: database roles and the trusted worker commit boundary are not implemented; the storage functions must not be exposed to untrusted callers. Dependencies are stored as identities, but their provenance, existence, page binding and current availability are not yet verified. Selection changes, invalidation, route/lease fencing, compare-and-swap and import handling remain for later tasks. Candidate JSON currently disallows floating-point values, so real extraction outputs containing floats require an explicit canonical representation or a narrowly scoped correction before integration. The resolver relies on role-protected immutable rows; direct SQL mutation and deployment role separation have not been verified. The PostgreSQL application-level acceptance tests remain unverified, so V02 is not declared fully complete. No production rollout, GPU work or other drafts were touched.

Strongest alternative: reuse mutable `document_page_versions` with an accepted Boolean. Rejected because changing its payload can silently change the meaning of an existing decision.
