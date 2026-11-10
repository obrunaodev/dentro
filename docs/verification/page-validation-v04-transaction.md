# V04 queued request and transaction checkpoint

Base `843e1ad`, isolated branch `codex/page-validation-v04`, 2026-11-10. This is an incomplete staged implementation; it is not connected to the worker dispatcher or deployed.

Added coalesced routed queue requests, a request snapshot, and a transaction primitive that verifies the lease and route, locks the request, rejects an advanced snapshot or selection generation, inserts a decision and selection, records an outbox entry and acknowledges the job in one transaction. The outbox has no consumer yet. Existing verifier jobs remain unchanged.

An isolated PostgreSQL 16 container and the existing CPU image ran `python -m unittest test_page_validation_jobs -v`:

```text
Ran 4 tests in 2.116s

OK
```

Two cases ran on each database: successful atomic records/acknowledgement and refusal of duplicate completion under a lost lease; changed request commits no decision/outbox. The container and network were removed. These tests do not establish concurrent source/policy mutation, crash recovery or a security boundary. `git diff --check` passed.

Outstanding V04 work: attach the real supervised CPU handler to queued requests, define and enforce native/candidate/OCR/proof immutable dependencies, authenticate worker output, provision distinct restricted runtime roles and protected decision writes, enforce selection concurrency across different requests, consume the outbox, and add PostgreSQL barrier, role-denial and crash tests. The current primitive accepts a caller-supplied proposal and must remain unwired until that trust boundary is implemented. The request snapshot does not independently track changing source evidence or global desired policy; route changes alone are insufficient. Do not use it for current catalog publication.

Strongest alternative: enable the primitive in the existing dispatcher immediately. Rejected because shared database credentials and caller-supplied proposal data do not establish authoritative validation.
