# ST14 candidate concurrency and corrupt evidence

Baseline `b809d48`. The retained PostgreSQL 16 candidate on iaia supplied the schema, grants and four password logins. Each run used a fresh database cloned from `dentro_candidate_st14`. Faults and storage-mode changes were confined to these clones. The passing runner is `dentro-st14_race_final1`; its database is `st14_race_final1`. It used an isolated network namespace, one CPU, 1 GiB RAM and no GPU. The test coordinator held all four candidate credentials so it could deliberately interleave transactions. Each connection authenticated as its intended service. The earlier credential qualification separately tested single-secret process isolation.

| Scenario | Observed result |
| --- | --- |
| Two appends share one snapshot | The concurrent second writer received contention. Aborting the first left no root. Retrying after successful commit produced two observations sharing one root. |
| Migration versus assessment | Holding the runtime read fence prevented conversion. Holding the migration transaction prevented competing publication. After conversion the stale token failed and the fresh token published. The same stale-publication protection held during and after reversal. |
| Source, page decision or lease changes | A real publisher paused at its database commit lock. A second session revoked the source, replaced the accepted decision with a rejection, or expired the lease. Each case prevented publication. |
| A newer fact request arrives | The worker read the original revision and blocked at reference traversal. The producer committed a newer revision. The old revision alone was marked complete and the job returned to the queue. |
| A stored literal changes; manifest entries disappear | Both fixtures had been visible in the public and saved catalogs and usable in chat. Both disappeared from both catalogs and returned empty legacy history after damage. Chat returned HTTP 404 without invoking the model. An independent healthy entry remained visible and chat still returned HTTP 200. |

The public catalog used a deliberately eligible cached snapshot. The regression checks positive visibility before damage to rule out filtering by geography, dates or login. The chat test exercised the actual ASGI endpoint with a test double only at the model call. The manifest fault removed slot entries; the snapshot header remained. No extraction or inference service was required.

Final output: `Ran 5 tests in 8.840s`, `OK`. Earlier failures were test setup errors, including an owner-only test initializer, an invalid fixture job kind, and an inline-only downgrade while referenced records existed. The final tests use the supported rollback-compatible mode. Database locks and observed waiters establish ordering instead of timing sleeps to guess when a worker is ready.

This receipt qualifies the requested ST14 concurrency and corruption checks on the synthetic candidate. It does not measure a full-copy migration, catalog coverage or model answer quality.
