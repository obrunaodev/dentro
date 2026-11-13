# P05 checkpoint — incomplete

Baseline 2d99c95. Added an isolated exact-reference pagination primitive and five SQLite/PostgreSQL tests. It is NOT wired into reassess_archive or document_facts; existing runtime behavior is unchanged. No deployment or live-service operation occurred. Only the disposable local test database/client were started; database is stopped.

Tests: Ran 5 tests in 11.345s, OK. Fixtures include 1,000 unrelated observations, 221 exact references, multiple URLs per observation, nonpositive IDs and a new observation beyond the captured ceiling.

The EXPLAIN test only establishes that an index is used, NOT the P05 acceptance criterion. Actual plan uses source_document_reference_observation and filters digest, removing 1,000 unrelated rows. Execution time 0.177 ms on this fixture is not live throughput. Raw plan: /Users/bruno/.local/state/dentro/p04-20261113/p05-reference-tests.log. Strengthen this test to require digest in the index condition before declaring that gate passed; do not disable sequential scans to manufacture proof.

Remaining implementation:

1. Verify a digest-leading access plan under interleaved document identities. Consider a covering index only after checking actual schema allocation; existing primary key already leads with digest, so inspect cost/heap access before adding redundant storage.
2. Persist traversal revision, fixed ceiling and observation/URL cursor under the worker lease. Queue continuation and cursor must commit atomically. A crash before checkpoint may replay existing idempotent record_source_run calls, but must not skip references.
3. Replace whole-run and payload-LIKE lookup with this bounded path. Resolve latest applicable source/URL evidence; exclude derived/reclassification records and unrelated documents without carrying an unbounded seen set between turns. Keep P02 publication fences.
4. Integrate P04 missing-history handling without calling a whole-history loop. Deferral must remain visible, resume through existing queue mechanisms, and preserve unrelated exhausted jobs.
5. Complete requested_revision only after the captured revision exhausts its traversal. A newer requested_revision must remain pending and restart with its own captured cursor/ceiling.
6. Return Acknowledged for atomically requeued work so worker.process_job does not finish it again. Add actual queue fairness, restart, crash/retry and revision-race tests; then run affected extraction/fact regressions.

Strongest alternative rejected: adding LIMIT 100 to the existing query while retaining unconditional completed_revision writes; this would falsely complete classification after one page.

P05 remains incomplete. This receipt is a checkpoint, not a release approval or acceptance proof for integration.
