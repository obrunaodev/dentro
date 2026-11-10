# A03 replay group limits: verified deferral and visibility

9 November 2026. This is a local change based on `0bed821`; it does not enable replay for groups above 32 indexes or for incompatible/unready peers and is not deployed.

## Behavior

A replay is still rejected safely when there are more than 32 indexes for one source, PDF and raw version, or when a related index is unfinished or has a different authority, reader, record or date context. The first condition now records `gazette_replay_group_over_limit`; the second records `gazette_replay_peer_not_ready`. Previous `gazette_replay_multiple_indexes` values remain readable and are replaced when the next attempt assesses the group. On successful replay all three reasons are removed.

Account source coverage now counts distinct current PDF resources per stored blocking cause, excluding stale reader/resource revisions and completed indexes. If multiple indexes for the same edition have different recorded reasons, the limit reason takes precedence, then a peer-not-ready reason; this prevents counting the same edition twice. The browser explains that oversized groups require engineering work, while other related indexes may need to complete or require technical investigation. This is visible to the affected user's selected source; it is not an automatic repair or a claim that every edition is covered.

A 33-peer synthetic regression confirms that exceeding the existing bound starts no replay, leaves all 33 generations unchanged and retains the original act's evidence. A second regression confirms an unfinished peer is deferred and the reason clears once that peer completes and replay begins. No source or concurso names are embedded in the logic.

## Verification

The two new reason assertions were run before the implementation and produced `Ran 2 tests in 2.105s` / `FAILED (failures=2)` because both returned the old generic reason. After the change, focused SQLite and isolated PostgreSQL tests including both cases and current-reader/account-scoped counts returned:

```text
Ran 6 tests in 11.809s

OK
```

The final full prepared-runtime run of `test_ingestion_gazette_replay test_ingestion_account_coverage`, with isolated PostgreSQL and `DENTRO_DOWNLOAD_RESERVE_BYTES=0` in the test container only, returned:

```text
Ran 59 tests in 83.778s

OK
```

`NODE_PATH=/Users/bruno/projects/dentro/frontend/node_modules node --test frontend/test/ingestion-coverage.test.cjs` returned `# tests 11`, `# pass 11`, `# fail 0`. `tsc --noEmit` exited 0 using a temporary symlink to the workspace's existing dependencies; the symlink was removed. An earlier TypeScript invocation without that module resolution failed due to missing React/JSX types. No packages, GPU jobs, live services or other drafts were changed.

## Remaining implementation

The 32-index transactional cap remains a release gate. Removing it safely needs a durable source/resource/raw-version group fence and public mask committed before any batched generation changes, persisted membership and progress in bounded batches, current authority/reader revalidation for each peer, and a publication/replay barrier until all affected workspaces have been reprojected. `_verify_act` currently allows evidence to match any qualifying peer because older act locators do not identify a single index. Registration and admission must synchronize with the new group fence; otherwise an unfenced peer can authorize stale evidence during a batch.

Peers with different or unready contexts must be requalified from their own official evidence and not blindly restarted. A correct implementation needs PostgreSQL races for admission, registration, authority revocation, restart, source pause/resume and workspace merges, plus a >32 end-to-end case that preserves independent evidence. A single larger SQL LIMIT is not an acceptable fix: it retains unbounded lock time and does not solve incompatible authority contexts. Browser end-to-end behavior and production performance remain unverified.

## Staged-fence investigation

A prototype that locked the shared resource row in `_verify_act` before taking the admission pool rejected an unadvanced peer under a pending replay. It is **not included in the implementation**: a deterministic PostgreSQL test reproduced a deadlock between the proof-before-pool path and a pool-before-resource writer. The diagnostic test reported `Ran 1 test in 2.420s / OK` because the test explicitly expected PostgreSQL to detect a deadlock; this is evidence of a defect in the prototype, not successful concurrent operation.

A separate deterministic PostgreSQL diagnostic reproduced an existing baseline lock inversion without the prototype: `admit_record` can hold a discovery-record lock from `require_record_context` while waiting for the admission pool, while `_apply_projection` holds the pool and waits for the same record. On a separate clean worktree at `3284cc7` the diagnostic reported `Ran 1 test in 2.158s / OK` because it expected `deadlock detected`. The exact deadlocking sequence was coordinated with two test transactions; it does not establish a live frequency. This must be resolved with replay work, preserving the need to lock parent evidence before the pool.

A later nonblocking per-source/resource advisory scope avoided that specific blocking pattern in initial synthetic tests, but it also raised `RouteChanged` on contention. The current worker treats `RouteChanged` as permanently superseded and cancels the job. A transient busy lock must instead have a distinct retry/defer path that does not spend attempts, and non-worker callers must handle it explicitly. The advisory prototype is not included or release-ready. Its experimental patch is saved only at `/tmp/dentro-a03-nonblocking-group-fence.patch`; do not apply it without fixing the transient-error contract and running full concurrency tests. An earlier broad experimental command failed with `ModuleNotFoundError: No module named 'test_ingestion_permissions'`; that module name was incorrect and that run is not claimed as a pass.
