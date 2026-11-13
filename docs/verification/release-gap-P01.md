# P01 — two-connection PostgreSQL read-to-commit diagnostic

Status: **P01 diagnostic complete; a release-blocking stale-catalog defect is reproduced. No P02 repair implemented or deployed.** Base `d72494f`, application code `57b6ba3`. Started 13 November 2026 at 19:05:59 UTC; deadline 19:50:59 UTC. Completed within that limit. P00 was rechecked: its matrix covers the requested evidence scopes, conditional route rules, schema allocation caveat and primary owner per gap. Unknown live state remains an explicit later gate, not unfinished P00 implementation.

## Result

The diagnostic ran seven scenarios at each of two I/O boundaries on real isolated PostgreSQL. The expected behavior checks deliberately fail where current code is unsafe:

```text
baseline _persist_source_run PASS
baseline _materialize_source_run PASS
reject _persist_source_run FAIL
reject _materialize_source_run FAIL
rotate _persist_source_run FAIL
rotate _materialize_source_run FAIL
replace _persist_source_run FAIL
replace _materialize_source_run FAIL
revoke _persist_source_run FAIL
revoke _materialize_source_run FAIL
grant _persist_source_run FAIL
grant _materialize_source_run FAIL
lease _persist_source_run PASS
lease _materialize_source_run PASS
DIAGNOSTIC: 14 checks, 4 passed, 10 failed
```

Exit **1** is intentional evidence of the defect, not a passing regression suite. No cases skipped and no setup errors in the final run. The diagnostic lives outside normal test discovery in `release-gap-p01-race-probe.py`; P02 must convert these negative cases into passing regression tests. The JSON companion stores sanitized per-case results and image/source identities.

| Mutation after read | Catalog after writer resumes | Current facts under valid v2 read ownership | Consultation context |
| --- | --- | --- | --- |
| None | One valid entry | One contributing fact payload | Pages 1 and 2 |
| Reject page 1 | **One stale entry containing the old IT role/dates** | Old contributing facts excluded | Page 2 remains usable |
| Rotate required policy and reject under new policy | **One stale entry** | Old facts excluded | No page text; an empty document wrapper is possible |
| Select a different accepted page-1 candidate | **One entry still using old page-1 text** | Old facts excluded | New page 1 and unchanged page 2 |
| Revoke official publisher through registry revision | **One stale entry** | Old facts excluded | No documents |
| Revoke owning resource grant | **One stale entry** | Old facts excluded | No documents |
| Expire writer lease | No new entry; write raises `LeaseLost` | Independently valid pre-existing facts remain | Existing valid pages remain; acknowledgement also refuses with `LeaseLost` |

The ten failures are five defect scenarios at two boundaries, not ten independent root causes. Raw fact history remains two rows in all cases. Retaining those rows is correct; exposing obsolete derived catalog fields is the failure. Current consultation and fact readers correctly exclude invalid evidence in the tested paths. This is a backend public-record/consultation-context reproduction, not a browser or HTTP disclosure test.

## Fixture and concurrency fidelity

The setup uses the existing real admission/download/materialization/extraction/fact fixtures: qualified synthetic official publisher, a confirmed concurso workspace, immutable two-page PDF, current accepted page selections and stored facts. Synthetic accepted candidates establish a controlled starting state; they do not claim OCR or model accuracy. Setup uses CPU extraction to produce the fixture. **No extraction, OCR, subprocess or model inference is allowed during the measured read/write interleaving**; these I/O entry points are blocked by the diagnostic, and the containers have no route to external services.

The writer holds a real leased `document_classification` job and uses the restricted application login. The validator uses a separate restricted login provisioned by the existing `deploy/maintenance/provision_page_validation.py`, without weakening permissions. Both source and shared routes are explicitly legacy for this compatibility-path fixture; the validation request pins that same valid protocol. No v2/legacy concurrent ownership is fabricated.

A worker thread executes actual `record_source_run`. A gate at `_persist_source_run` or `_materialize_source_run` stops only at the repository I/O boundary; assessment and resolver functions are not mocked. The gate keeps an idle PostgreSQL connection open while another connection performs the mutation; different backend PIDs are asserted. The gate is released only after the mutation commits, not by a sleep.

Rejection, replacement and rotation use actual `enqueue_validation` and restricted `commit_validation`, including immutable decision, selection, outbox and acknowledgement. They are not merely manual selection edits that omit invalidation events. Source revocation uses actual `SourceRegistry.revise`. Grant revocation and lease expiry update the corresponding fixture rows through a separate database connection.

For fact-reader verification only, after the writer/acknowledgement finishes, the isolated fixture's source/shared read ownership is changed back to v2 under new epochs. This permits the actual `_workspace_facts` reader to evaluate current stored facts rather than returning zero merely because legacy mode blocks its read. These transitions occur after the race and do not authorize the old writer. The consultation reader is inspected before that transition.

## Root cause and P02 repair boundary

`repository.record_source_run` builds a refreshed, assessed observation before `_persist_source_run`. Persistence verifies the lease but does not bind that observation to still-current page policy/candidate/decision/generation and current authority/permission. `_materialize_source_run` then uses the serialized assessment to create an automatic opportunity. Its duplicate, lease and version guards do not establish that those page decisions remain current.

Consequently, a correct current-policy reader and request-time fence are insufficient: validation can advance after either read or observation persistence, and the old observation can still create a catalog entry. The actual validator emitted its outbox event before the writer resumed, yet the direct backend public records still contained the stale entry. This diagnostic does not assert that every asynchronous publication surface has already run or leaked it.

P02 should carry exact evidence identities through the source-run write and publication-capable materialization, then recheck them with existing document/authority/lease fences at the decisive transaction. Preserve stale observations as history if useful; refuse their current projection. Guarding only the earlier classification request or rereading before entering `record_source_run` does not close the second tested boundary. Keep expensive assessment outside locks. Test all-pages-rejected replacement, newer desired revision during processing, transaction interruption, idempotent retry and unchanged accepted reuse as specified in P02. Do not modify numeric quality rules, ownership algorithms or add extraction/model work.

Strongest alternative: rely on downstream event delivery or current chat readers to hide stale results. Rejected because the real public-record reader already returns a newly published entry contradicted by its current evidence. The existing safe readers and lease guards must remain intact during P02.

## Runtime, commands and preserved state

Prepared CPU image `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`; PostgreSQL image `sha256:dc638cdfb3aa32b6ff16a84de36d866b2c9f1089da8b6f23b060f874d3e1e8ce`. Task DB `dentro-p01-20261113-db`: network none, no exposed port, 1 CPU/1 GiB, 768 MiB tmpfs database. Client: shared only that DB's isolated network namespace, 2 CPUs/2 GiB, read-only worktree/root and 256 MiB tmpfs. No GPU devices, packages, images or live application access.

The existing disposable client command is `python /proof/probe.py baseline _persist_source_run`; the final script runs the complete fixed matrix regardless of those retained compatibility arguments. `PYTHONPATH=backend:backend/tests`; test URL points only to the task DB on loopback. Test-only disk-reserve override is zero. Private script/logs: `/Users/bruno/.local/state/dentro/p01-20261113`. Full replay command used after DB readiness:

```text
docker start -a dentro-p01-20261113-probe
```

For a fresh runtime, mount the committed diagnostic at `/proof/probe.py` and provide a writable `/proof` for its logs; use a new isolated PostgreSQL target and the pinned CPU image/limits above. Do not point it at a live or retained production-copy database. The committed script differs from the final executed script only by its explanatory module docstring.

Exploratory attempts are not final evidence: initial manual-selection probes established the candidate failure; a trusted-commit run correctly failed because it used a superuser instead of a restricted validator; fixture roles were corrected using the existing provisioning command. A later run expected policy rotation to remove even an empty document wrapper; the assertion was narrowed to the actual safety requirement of no page text. Local Docker storage prevented allocating more client containers, so the task reused its own stopped client rather than pruning others. One restart attempt ran before PostgreSQL readiness and failed at connection setup; readiness was then explicitly verified and the final complete matrix rerun. Final evidence has no such errors.

The task database was stopped cleanly after verification; no task container remains running. Existing local PostgreSQL containers, live data, shared bare-metal services, GPUs and other drafts were untouched. No automatic retry loop or background monitor was installed. Only this report, the sanitized JSON and diagnostic script are changed. `git diff --check` and diagnostic syntax/evidence checks passed; no normal-suite pass is claimed.
