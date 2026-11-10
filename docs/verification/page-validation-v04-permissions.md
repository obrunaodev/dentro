# V04 permissions and handler checkpoint

Base `6e7857f`, isolated branch `codex/page-validation-v04`, 2026-11-10. Added a handler that reads request/candidate/native records, runs the CPU child through admission and supervision, and calls the transactional commit. It is not registered in the dispatcher or deployed. Unresolved dependencies are requeued without spending retry budget. The commit boundary rejects PostgreSQL superuser/role-administrator logins and requires membership in the validator group. An advisory lock serializes a document/page/policy selection even before its row exists.

Added a migration-owner SQL script creating the non-login validator group and granting decision insertion and selection writes. It does not provision service login credentials, revoke privileges from existing explicit grantees, or transfer table ownership. Those deployment operations and deny tests for a real API login remain required. The test role fixture grants broader unrelated-table permissions for queue testing; this is not a production permission configuration.

Disposable PostgreSQL verification:

```text
python -m unittest test_page_validation_jobs -v
Ran 6 tests in 3.102s

OK
```

Includes execution as the restricted role, refusal of migration-owner execution, forbidden decision UPDATE, stale request rollback and expired duplicate completion. Container/network removed. No production changes.

V04 remains incomplete: immutable dependency provenance and policy/source changes are not fully fenced; snapshot eligibility is insufficient for public use; the handler has no end-to-end test under restricted roles; dispatcher registration and real login provisioning are absent; deterministic concurrency/crash tests and outbox integration remain. Do not enable it in production or describe these records as authoritative yet.

Alternative: allow the migration-owner login through the commit path. Rejected because an owner/superuser can bypass normal table restrictions.
