# A03 large gazette replay groups — isolated prototype

9 November 2026. Based on `c121a87` plus reviewed lock-contention commits `5ddeff8`, `2a4d59a`, `b93e15b`, `a5d940c`. No deployment or live queue/GPU changes. This is a bounded implementation candidate, not a nationwide coverage or release claim.

A group larger than 32 now begins one source/resource/raw-version replay event. A PostgreSQL nonblocking proof-scope lock is acquired before resource/index locks, so an in-flight act proof causes retry rather than deadlock or cancellation. While peer generations are staged, old act proofs for that resource version are rejected. At most the requested number of peer indexes are fenced per transaction; a durable cursor and member table survive a restart. After affected workspace projections clear, peers are released in bounded turns. A persisted round-robin release cursor prevents a paused source from starving other groups.

Compatible unfinished peers restart at page 1 from shared validated page caches after the barrier, with their old cursor retained in `gazette_index_contexts`. A peer with a different context retains its old cursor, stays partial, and is requalified from its own current official listing by the existing bounded scheduler; registration and scheduling commit together. Missing archives and unavailable readers leave explicit `requalification_error` details on the partial index. Source authority, reader, record revision, current bytes and ownership are rechecked before release. A revoked source cannot release peer work. Edition handoffs defer during group work instead of being cancelled, and resume without spending attempts after the owner reindexes. Superseded act payloads, including unresolved non-candidate acts, are retained by content fingerprint in `gazette_index_act_versions`.

Focused prepared-runtime SQLite and isolated PostgreSQL tests at the near-final tree returned:

```
Ran 20 tests in 51.315s

OK
```

These cover 33 peers, 4-at-a-time staging and release, proof and admission contention, source revocation/reapproval, incompatible-peer requalification, missing archived evidence, no-work-loss handoffs, atomic scheduling rollback, paused-group fairness, and retained unresolved act evidence. A later proof-scope lock-order improvement and changed transient registration behavior are included in the subsequent compatibility run; report its actual final output separately. An earlier combined 184-case run failed once due to simultaneous tests on the same PostgreSQL server contending on the intentionally global admission lock; its result is not a release pass.

Independent lock review contributed fixes for ready/running peer progress, source revalidation, paused-source fairness, owner refresh fencing, transient handoff deferral and atomic requalification. Outstanding review/release gates: full integrated suite on the final tree, production-shaped migration and lock-hold benchmarks, externally cached/raw historical snapshot controls, complete official 69-page replay and browser behavior. The current implementation handles staged peers with different current contexts by retaining them partial until their own listing requalifies; malformed/corrupt context is not silently accepted. A non-ArchiveEvidenceUnavailable ValueError produced by malformed archived listing replay is not converted into a requalification wait, and must be checked before release. No user-specific location or concurso is hardcoded.

The strongest alternative was raising the old 32-peer limit. It was rejected because a larger single transaction would increase lock time and still allow an unadvanced peer to authorize old acts.

## Final compatibility run

The final tree, including the proof-scope lock-order move and transient edition-handoff deferral, was checked against `test_ingestion_gazette_large_group test_ingestion_gazette_replay test_ingestion_edition_acquisition` using the prepared runtime and isolated PostgreSQL. Output:

```
Ran 61 tests in 96.127s

OK
```

This supersedes no release gates: a non-`ArchiveEvidenceUnavailable` `ValueError` from reparsing a changed or malformed archived listing may still propagate from peer requalification; production-copy migration, full official PDF replay, all compatibility suites and independent final integrated review remain outstanding. One earlier run overlapped another suite on the same PostgreSQL server and failed one test with transient admission-pool contention; it is not represented as a pass. This branch is a prototype and must not be deployed without those gates.
