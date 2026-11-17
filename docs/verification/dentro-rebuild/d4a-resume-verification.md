# D4-A resumed verification

The resumed work uses the restart checkpoint and exact source-bound readiness
decisions. QA found two defects. A focused withdrawal test depended on a fixture
created by a different test, and equal integer/float representations of an empty
OCR crop could create separate physical jobs. The test now establishes its own
counterpart, and the assessment uses the observed crop. The current-assessment
comparison checks canonical bytes so a historical alternate encoding stays stale.

The first combined local rerun picked up an in-progress D4-B migration from the
shared mount. A later test setup applied an intermediate revision 67 to the
isolated `autonomous20261117` database. The original fixture and its history are
retained. A private PostgreSQL 16 copy preserved the evidence and restored the
exact ledger through 66 into `d4aproof20261117`. A detached test checkout fixed the
migration inputs. The long combined command reached its 300-second runner limit
under the current local CPU load. It has no passing verdict.

The resumed D4-A suite and standalone withdrawal test passed on the isolated copy.
The two older mixed OCR tests that had failed or timed out in the combined command
were rerun directly on that copy and passed. A separate mixed concurrency test
now waits for the configured 90-second crop budget before asserting completion.

```text
Readiness and standalone withdrawal
Ran 14 tests in 40.070s
OK

Mixed worker mutation and stale-policy fence
Ran 2 tests in 45.878s
OK
```

These runs exercised the current D4-A scope and the troubled mixed worker cases.
They used the pinned CPU client with the existing candidate S3, offline models,
and a private PostgreSQL copy. The full D4 acceptance still needs the integrated
dispatch and cited review workflow. The original service inventory and draft hashes
matched the resume baseline.
