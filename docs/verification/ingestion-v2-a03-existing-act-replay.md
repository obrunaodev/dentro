# Gazette existing-act replay — implementation and limitations

2026-11-09. Worktree `codex/gazette-reconcile`, based on `bd0a57e`. This is isolated implementation and fixture evidence, **not deployment or proof of complete A03**. No live services, GPUs, production data or unrelated drafts were modified.

Recovered editions that already contain acts can start a fenced replay only when the existing incremental publisher and all v2 routes are available. A transaction advances the edition generation, records a durable event and prevents publication while existing dependent workspaces are found in bounded batches. It requests fresh workspace projections before resuming edition indexing. Existing facts and links are retained, not deleted. An old act used as a workspace's sole identity becomes preliminary until current evidence is re-admitted. If source authority or record/reader/bytes change, the event retracts under current source ownership but leaves the old edition partial rather than replaying stale input. New owner epochs cause another bounded scan and reprojection. A source removed from user preferences does not prevent the event from progressing while its v2 route remains available. Requalified unchanged acts are re-admitted and reprojected. The event stores the minimum catalog revision that must be publicly published after retraction; user-facing consumers must suppress stale claims until then.

An official act locator does not name its original index. Therefore, when multiple indexes exist for the same source/resource/raw revision, the candidate **defers** replay with stored reason `gazette_replay_multiple_indexes`. Resource registration and replay start share a PostgreSQL resource-row lock; a new competing index cannot be inserted during the transition. This reason is stored in `gazette_indexing.payload.waiting_reason`; this change does not add browser or administrator handling for it. Multi-index grouped replay is still required.

A permanently paused source/shared/publication route can leave the publication barrier pending until a valid v2 owner is restored. An independently valid identity/fact for the *same* workspace has not yet been verified in a full replay fixture. During a pending event, direct and snapshot reads also require the separately reviewed API guard; do not deploy this code by itself. Disabling the incremental publisher or deploying a writer that bypasses the publication barrier while an event is active is unsafe. Production-shaped scan/query performance and operator recovery remain unmeasured. Full official TCE-MG edition replay is not proven.

Verification in `dentro-ingestion-v2:test` with isolated PostgreSQL 16 and SQLite, test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`:

- The final targeted suite at `3843bc9` (before the extra two-assertion test commit) returned `Ran 18 tests in 26.016s` / `OK`. It includes a real projection/retraction/re-admission fixture, new act discovery after page recovery, revoked authority, original-scope removal, changed source listing, owner pause/resume, missing publisher, historical record versions and PostgreSQL in-flight admission fencing. The targeted extra duplicate-index test returned `Ran 2 tests in 2.658s` / `OK`.
- A concurrent PostgreSQL race using distinct listing records verified registration cannot insert a competing partition while replay owns the resource: `Ran 1 test in 2.270s` / `OK`.
- The broad prepared-runtime run at `59c9743` returned `Ran 196 tests in 159.581s` / `OK`. A final broad run at `3843bc9` is recorded separately by the coordinator when complete.

Strongest alternative: reset every completed edition's cursor and immediately reindex. Rejected because old grants, snapshots, act identities and concurrent workers could continue to publish stale or misattributed facts.

## Compatible multi-index grouping and independent evidence

The prior prototype refused every second index of the same source/PDF. This change atomically fences a bounded group of at most 32 finished, compatible indexes that share the same source, listing record/revision, reader, immutable document, authority fence and edition date. One resource-wide replay event scans dependent workspaces before all members can restart. Peers with different or unready contexts and larger groups remain deferred; this is not general multi-index support. The empty-index shortcut also checks peer acts and cannot bypass their retraction. A revoked source leaves every group member partial and marks each for requalification.

A real synthetic institution + gazette fixture admits both official sources into one workspace, extracts an independent institution PDF with an IT role, then replays the gazette. The institution identity and IT role remain active after the affected workspace projects. SQLite and PostgreSQL: `Ran 2 tests in 3.638s` / `OK`. This does not prove automatic identity substitution if the stored identity points only at the obsolete gazette act.

The two-index grouped replay and incompatible-peer tests passed on SQLite and PostgreSQL: `Ran 4 tests in 3.521s` / `OK`. The group test subsequently exercised both completed reindexes and passed on both databases (`Ran 2 tests in 2.558s` / `OK`). The empty-index/peer-act bypass regression passed (`Ran 2 tests in 2.422s` / `OK`), as did grouped revocation/reapproval (`Ran 2 tests in 2.556s` / `OK`). A broad initial run of the grouping implementation returned `Ran 122 tests in 118.227s` / `OK`. After the peer-act shortcut change, the replay and repair suite returned `Ran 80 tests in 80.402s` / `OK`; the additional revocation test was run separately as above. All tests used prepared image and isolated PostgreSQL plus SQLite; no live/GPU changes.

A paused source may still hold global snapshot publication pending; do not deploy until a properly scoped snapshot and API guard can protect affected items while allowing unrelated ones through. The grouped replay still needs integration with that guard, an independent concurrency/security review, and actual official-source replay before completion.

## Paused-source masking prototype and remaining gates

On 9 November, after the previous receipt, the isolated branch integrated the scoped API guards and added a paused-source snapshot mask. During a paused replay it omits affected workspaces from new raw snapshots while keeping their API read guard active; source route changes and alias merges advance revisions. Unfiltered legacy/manual snapshot exporters refuse to write while replay masks are pending. Grouped replay and current-vs-independent-source fixture work are included. Peer indexes with incompatible contexts or groups above 32 remain deferred.

A saved agent run reported `Ran 152 tests in 164.239s` / `OK`. An independent run on the exact uncommitted tree used the existing `dentro-ingestion-v2:test` image and isolated `dentro-a03-group-pg` PostgreSQL, with `PYTHONPATH=backend:backend/tests`, `DENTRO_DOWNLOAD_RESERVE_BYTES=0`, and `python -m unittest test_ingestion_gazette_replay test_ingestion_replay_guard test_ingestion_gazette_repair -q`; output:

```text
Ran 114 tests in 140.822s

OK
```

The earlier separate snapshot and review API suites failed at setup with `RegistryNotInitialized`, also reproduced on the clean baseline; they are not claimed to pass. The admin review endpoint reads and modifies `REPO.opportunity` directly and has not been proved protected against a concurrent replay. Production-shaped lock latency, historical snapshot/CDN access, all direct/manual exporter paths, and a full 69-page official end-to-end replay remain unverified. The external usage limit interrupted both collaborating agents before completion. This prototype is retained only on the isolated replay branch and is **not approved for deployment or proof of complete A03**.

Read-only host check on 9 November: `dentro-api-1` publishes container port 8000 to `127.0.0.1:18735` and mounts the `dentro_app_data` volume at `/data`. The displayed running Dentro containers had no other published host ports. This does not prove that an external tunnel, reverse proxy, CDN, old snapshot URL, or another host cannot serve a copy; deployment verification remains required.
