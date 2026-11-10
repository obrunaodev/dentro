# V04 — CPU child and outstanding trusted-worker integration

Date: 2026-11-10. Base `829298d`; isolated branch `codex/page-validation-v04`. Started at 13:49 -03 and stopped within the 45-minute limit. Other drafts and live services were not changed. V04 is incomplete and is not deployed.

## Implemented

`app.page_validation_cpu` reads one bounded request, rejects duplicate JSON keys, non-finite JSON constants and unexpected fields, forces CPU visibility, and computes one proposal against pinned PDF bytes using an isolated empty temporary OCR cache. It outputs a proposal only; it does not store or authorize a decision. It never invokes Qwen. Private files stay outside Git.

Tests invoke the child with the real PDF and matching retained page response, and exercise it under the existing supervised admission machinery. Additional tests change the external OCR cache between runs and verify identical results, reject incorrect PDF digest and malformed input, and check physical child-exit receipt before releasing a CPU slot. The supervisor exercise uses an isolated SQLite queue; it does not establish PostgreSQL concurrency or integration with the actual production queue handler.

```text
python -m unittest test_page_validation_cpu test_page_validation_proposal test_positional_url_evidence -q
Ran 29 tests in 16.442s

OK
```

The first supervisor test attempt failed because the test enqueued a v2 job without a v2 route fence; the fixture was corrected to capture the route before enqueueing. The subsequent run passed. No production job or state was changed. The existing CPU test image ran without a GPU or network.

## Still required to complete V04

1. Bind an actual queued worker request to immutable candidate, native candidate, exact policy, OCR/proof evidence, source route and generation. Add a versioned request and coalescing, preserving pending legacy verifier jobs.
2. Run this child through `ready_subject`, `admit_turn`, and `run_controlled_process` in the actual handler. Validate child result and physical-exit receipt, distinguish unavailable dependencies from bounded malformed-output retries, and do not release unconfirmed physical execution.
3. In one short transaction, enforce current lease, route, source/grant, candidate/dependency hashes and current policy/generation; atomically insert decision, compare-and-swap selection, enqueue bounded invalidation/wakeup and acknowledge the job. Cover crash and duplicate cases.
4. Implement and verify actual database role separation and immutable write restrictions before calling any decision authoritative. The current compose passes the same `DATABASE_URL` to multiple services, so an application function or a result hash alone cannot establish a trusted writer boundary. Verify permissions using distinct PostgreSQL connections and ensure imported payloads cannot manufacture a current decision.
5. Add deterministic PostgreSQL concurrency tests for source, input and policy changes during compute, lease loss, crash before/after commit, duplicate/coalesced requests and physical slot fencing. Run old verifier compatibility tests and an original-PDF end-to-end worker test.

The output can be forged if an untrusted caller can replace the child command/result or call decision storage directly. Consequently no current selection is written by this change. This is not merely an omitted deployment step: treating this helper as an authoritative worker would bypass V01's trust contract.

Strongest alternative: accept the child output and update the page decision immediately through existing shared credentials. Rejected because unrelated services use the same database credentials and there is not yet a fenced transaction binding the output to live immutable inputs and route ownership.
