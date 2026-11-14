# P06 — Authenticated frozen retirement selections

Baseline `146efc2`, initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-13 23:34:17 UTC; deadline 2026-11-14 00:19:17 UTC. Scope is authenticated proof storage and assessment, with no cancellation, route changes, service deployment or production processing. Earlier drafts and receipts remain unchanged.

## Implemented contract

`app.ingestion_manifest_registry.register_manifest(repo, frozen, path, snapshot_id, candidates, artifact_root)` registers an explicit selection of 1–1,000 distinct IDs against a complete M01 artifact. `frozen` is the trusted frozen repository, not an uploaded caller assessment. The maintenance owner must keep that source frozen through capture and verification. The implementation rebuilds the complete manifest using the existing producer and compares its schema and all four tables, including original rows, decisions and duplicate relationships. It does not accept a caller-supplied digest as evidence of provenance.

Registration reads a private stable copy, checks both completion markers and the exact snapshot identity, verifies ordinary tables rather than views, and hashes the entire file. Verification checks a 60-second maintenance budget between producer batches; artifacts above 256 MiB are rejected. These bounds reject oversized work instead of starting an unbounded historical scan. They are maintenance limits, not performance estimates.

The immutable copy is published with a content-addressed filename only after the complete staged file has been flushed. Interrupted staging cannot leave a partial file at the registered destination. An existing destination must match its digest. A durable owner-written registry row binds the digest, snapshot, source snapshot identity, upper bound and exact candidate set. Registration is idempotent; later jobs cannot join the set even when their IDs sort below the old upper bound.

The source identity check is deliberately strict: a manifest from a different or subsequently changed source snapshot is rejected. This is an owner maintenance operation against the intended frozen source, not a tool for certifying arbitrary historical uploads or a claim that a logical database restore preserves PostgreSQL snapshot identifiers. Repeated registration of an already authenticated artifact uses the retained registry identity, without absorbing changes in the current queue.

`app.ingestion_retirement_selection.assess_selection(repo, registration_id, candidate_id)` takes identifiers only. It resolves the stored artifact, verifies its digest and registered content identity again, reads frozen originals, and obtains current rows and destination evidence from the database. Caller dictionaries and `retirement_authorized` values cannot supply proof. The existing preview assessor retains its default transition checks; only the new authenticated inspection path bypasses its caller-proposed transition preview and instead records actual database route state.

Only `contest_attach` and `document_link_attach` have duplicate-equivalence rules. Other kinds remain explicitly `deferred` with `unsupported_job_kind`. No free-text exclusion rule was added.

## Stored evidence and meanings

The additive schema allocation is version **58**, verified free in this worktree. `ingestion_registered_manifests` stores authenticated artifact identities. `ingestion_retirement_selections` stores versioned, content-addressed inspection receipts. Schema initialization adds these tables without a history scan; repeated initialization preserves their rows.

Each receipt includes the manifest/snapshot identity, original row fingerprint, representative ID/fingerprint where present, frozen origin/resource, destination association and retained provenance key, immutable and desired input identities, grant identity, actual captured route modes/epochs, proof revision, disposition and typed reason. A changed live row does not erase the frozen origin recorded for investigation. A nonexistent representative is recorded as absent, not given a fabricated fingerprint.

| Disposition | Meaning |
| --- | --- |
| `replacement_required` | The frozen duplicate pair is eligible for examination, but a currently executable/applied destination with retained origin provenance has not been proven. |
| `replacement_proven` | This inspection found a current destination, exact retained origin provenance, permission, immutable input and matching generation under its locks. This remains provisional evidence, not cancellation authority. |
| `deferred` | The supported rule cannot safely apply: for example an unsupported kind, changed original, missing route, or nonduplicate candidate. The old job remains untouched. |

All receipts have `retirement_authorized: false`. Missing route rows are stored as absent and defer assessment; no active epoch or lease is invented. Receipt changes produce a new identity rather than overwriting older evidence. Repeated identical assessments coalesce.

These functions and stored receipts are backend maintenance functionality only. No browser interface, public API endpoint or operator CLI was added in P06. PostgreSQL registration/assessment requires maintenance ownership; the application and validator roles have read-only access to the two new tables. Both initialization and the existing role-provisioning script revoke their writes. SQLite development uses its existing operating-system/file-owner trust boundary and does not simulate PostgreSQL roles.

## Lock order and P07/P08 ownership contract

Artifact copying, hashing, source verification and preliminary assessment happen outside the final proof transaction. That transaction takes these locks in order:

1. Shared route advisory locks in sorted route-ID order: catalog publication, shared resources and the resolved source where applicable.
2. Canonical workspace/alias rows in the existing canonical resolver's stable ID order.
3. The resource-state row, then the destination association row.
4. The exact resource grant with a PostgreSQL share lock, followed by revalidation of the current destination, permissions and immutable input.
5. Linked origin, source observation and source-run rows with share locks; exact retained provenance is checked.
6. Candidate and representative queue rows with update locks in sorted ID order; their complete current contents must still match the prepared rows.
7. The content-addressed inspection receipt insert, committed with the preceding checks.

SQLite uses the existing immediate transaction instead of simulated row locks. Contention is an operational failure, not a successful/deferred receipt: the transaction rolls back and the caller may schedule another bounded attempt. The new functions neither create replacement work nor mutate the old queue.

| Ownership state | P06 behavior / required later behavior |
| --- | --- |
| Active v2 destination | P06 may record `replacement_proven` against actual current fences and retained provenance. This is not a retirement permit. |
| Shared/catalog pause or epoch change | A prior receipt is stale evidence. P06 does not manufacture an active fence; a paused/noncurrent destination cannot gain a fresh positive executable proof. |
| Reactivation | P07 must revalidate identity, origin, permissions, bytes and actual new ownership, then establish exactly one executable replacement or a durable, atomically journalled activation obligation. Existing budgets/applied generations must be preserved. |
| Cancellation | P08 must consume the authenticated selection and recheck it at the cancellation transaction, rather than trust a stored positive boolean. Deferred or stale items cannot be cancelled as superseded. |

P08 must preserve the existing route locks, short queue-table maintenance lock and lease-drain protections, journal the proof/original/cursor atomically, and test its lock composition with destination writers. In particular, the existing queue-table lock is acquired before row-based destination proof; combining it with a writer already holding workspace/resource locks and waiting on the queue is a concurrency gate to prove with two connections, not an assumed safe ordering. P06 does not remove that lock or redesign ownership. Paused ownership alone is not proof that every in-flight writer has drained.

At the future cancellation/activation boundary, recheck the registered artifact identity and selected ID, both original rows, canonical workspace, exact provenance, current permission/grant, immutable input/generation, actual route epochs and executable work or the P07 activation obligation. No old preview dictionary, proposed epoch, revived dead job, reset retry budget or free-text reason can substitute. Employer/permission evidence and runnable-work state remain live dependencies; this P06 inspection is not a promise that they remain valid after its transaction.

**The existing `retire_jobs` command is unchanged and does not yet consume this new selection.** Proof-gated cancellation is P08 work. No retirement operation was performed on user or production queues. Existing migration tests continue exercising their synthetic legacy cancellation behavior; that is not evidence that the new retirement gate is deployed.

## Acceptance coverage

New tests run against real SQLite and PostgreSQL repositories and cover:

- Incomplete, wrong-snapshot, forged duplicate-reason and tampered registered artifacts; view substitution and altered registry selection identity fail closed.
- Absent selected IDs, modified original rows, a representative selected for retirement, and newly created jobs below the old high-water mark cannot become authorized candidates.
- Supported attachment kinds remain explicit; unrelated kinds are unchanged and deferred.
- Repeated registration/assessment produces one stable receipt without queue mutations.
- A proposed provenance edge is insufficient; exact retained provenance plus current immutable input and live permission is required for a positive inspection.
- Grant revocation, missing provenance and actual route pause withhold positive proof. Missing routes do not receive synthetic epochs.
- Interrupted artifact publication leaves no registration/partial artifact and retries successfully.
- Additive initialization twice preserves registered evidence and queue rows.
- PostgreSQL application credentials cannot register a manifest or insert forged proof after normal role provisioning.
- A second PostgreSQL connection holding a grant update prevents proof commit under a bounded lock timeout; no partial receipt or queue write remains, and retry succeeds after rollback.

The existing manifest, preview/destination, migration, exact-document-reference and validation-worker suites are also included. The latter includes two private-PDF tests whose input files are not available in this run; they remain explicitly skipped, not presented as fresh original-PDF evidence.

Strongest alternative considered: trusting a parsed SQLite manifest and a supplied digest/assessment. It would avoid source regeneration, but any caller could supply a self-consistent forged artifact. Owner-only durable registration plus comparison with the trusted producer establishes provenance without another secret, dependency or duplicated equivalence algorithm.

## Verification and preservation

Final results and source/log digests are recorded in the companion `release-gap-P06.json`. Private logs are under `/Users/bruno/.local/state/dentro/p06-20261113`.

```text
Ran 177 tests in 67.253s

OK (skipped=2)
```

This is 175 passing cases, including all 30 new P06 SQLite/PostgreSQL cases, and two explicitly skipped private-PDF checks. There are no failures or errors. Final application/test hashes match the frozen files used for this run. Python syntax checks and `git diff --check` pass. The test client exited 0 and its disposable database stopped cleanly.

An intermediate expanded run exhausted the task-owned PostgreSQL tmpfs after earlier test runs accumulated schemas. Its errors are retained in `final-tests.log`; they are not counted as passing checks. Only that disposable database was stopped/recreated, and clean reruns use its bounded WAL configuration. No application service, other test database, iaia/GPU consumer, package/image or live data was changed.

P06 is local backend proof work, not deployment, database recovery, source-cohort qualification, P07 continuity completion or release approval. The following phase's paused-cutover bridge and P08's cancellation integration remain separate work.
