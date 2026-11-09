# Completion plan P00/P01 baseline and trace

2026-11-09. Started 16:53:23 and inspected at 16:59:05 America/Sao_Paulo; overall requested deadline 17:38:23. Baseline `3629438` (`codex/coverage-c12`), clean before this task. No application or service changes; deployment: no.

## P00 — complete

The main worktree at `/Users/bruno/projects/dentro` is at `7a7fffc` and has unrelated modified drafts in `dispatcher.py`, `ingestion_facts.py`, `ingestion_hierarchy_invalidation.py`, `ingestion_schema.py`, `main.py`; untracked `ingestion_linked_act_policy.py`, `ingestion_native_cache.py`, `ingestion_native_cache_inputs.py`, `ingestion_projection_event_phase.py`, `ingestion_projection_frameworks.py`, `ingestion_projection_reduction_schema.py`, `ingestion_projection_values.py` and corresponding untracked tests `test_ingestion_native_cache.py`, `test_ingestion_projection_event_phase.py`, `test_ingestion_projection_outbox.py`, `test_ingestion_projection_values.py`. The untracked completion plan itself is also protected. None were modified by these tasks.

Separate clean worktrees at baseline `3629438`:

- Source A: `/private/tmp/dentro-completion-source`, `codex/completion-source`.
- Processing B: `/private/tmp/dentro-completion-processing`, `codex/completion-processing`.
- Migration C: `/private/tmp/dentro-completion-migration`, `codex/completion-migration`.
- Coordinator: `/private/tmp/dentro-completion-coordinator`, `codex/completion-coordinator`.

The plan remains accessible at `/Users/bruno/projects/dentro/docs/specs/concurso-ingestion-v2-completion-plan.md`. The C12 production-copy and C13 preview receipts exist at the clean baseline. Their test outputs are historical receipts, not test runs during P00/P01.

Shared-file rule: coordinator exclusively owns `ingestion_schema.py`, `dispatcher.py`, `worker.py`, `job_queue.py`, `main.py` and shared repository helpers. A/B/C propose changes; coordinator grants one exclusive integration slot. Schema numbers are assigned by coordinator after integration.

## P01 — incomplete: trace and evidence

Read-only SSH reported `/home/iaia/dentro-current` at `/home/iaia/dentro-releases/50f11e5-20261105T222243Z`, with `dentro-api-1` running image `sha256:45abb3f96e852ddc0ba093e607ab9d83d1856c38cf3bff15dc2e3f563a5b6920`. This verifies the symlink/container state, not the live routes, running worker configuration, code-image relationship or source coverage.

| Contract | Inspected code and evidence | State |
| --- | --- | --- |
| Account scope to sources | `research_workflow.py` reads `get_region_preferences` and `matching_sources`; `ingestion_dispatch.py` invokes `request_listing`. Complete account-to-dispatch chain and live routes not yet verified. | Unverified |
| Listing to admission | `ingestion_listing.py` records and requests `ingestion_admission`; `worker.py` dispatches listing/admission. `test_ingestion_listing.py` contains fixture chain and refresh tests. | Local code traced; tests not run now |
| Admission to owned work | `ingestion_admission.py:admit_record` records disposition or workspace, then calls `retain_record_inventory`; `ingestion_inventory.py` requests fetch/association for owned units. | Local code traced; complete bypass audit unverified |
| Shared writer | `ingestion_routes.py:capture_routes` accepts a configured route only for matching protocol; guard checks pinned epochs. Whether all live legacy callers are fenced has not been independently verified. | Mechanism present; end-to-end enforcement unverified |
| Legacy bypass risk | `repository.py` calls `record_workspace` without checking its return, then may call `register_link`; `linked_resources.py` queues legacy attachments. These paths exist under specific legacy conditions; this observation does not prove they run while a v2 route is active. | Confirmed legacy path; active bypass unverified |
| Association to publication | `ingestion_work.py` implements association request/start/complete; `ingestion_projection.py` calls `publish_workspace`. Full dispatch/extraction/fact path not traced here. | Incomplete trace |
| Legacy queue retirement | `ingestion_retirement.py:retire_jobs` selects broad kinds rather than C13 per-job decisions. C13 receipt confirms candidates are preview only. | Confirmed migration gap, M01–M04 |

A01, A02, A03 and B01–B04 are **verification-only**, not confirmed defects. Existing C12/C13 receipts provide targeted evidence, not proof of current production behavior. The exact runtime test matrix, extraction/facts callers and full scope-to-dispatch chain remain to be traced before marking P01 complete.

Focused local command `PYTHONPATH=backend:backend/tests python3 -m unittest test_ingestion_queue_manifest test_ingestion_listing -q` returned `Ran 43 tests in 3.333s` and `FAILED (errors=6, skipped=22)`. The errors shown include `ModuleNotFoundError: No module named 'pypdf'`; local environment is incomplete and PostgreSQL cases were not established. Re-run in the existing prepared runtime before drawing behavioral conclusions. Source inspection and SSH were read-only. One exploratory `rg` included nonexistent `backend/tests/test_ingestion_work.py` and reported `No such file or directory`; locate actual tests before running a suite. No claims of passing new tests.

Strongest alternative: use the dirty main tree as the integration baseline. Rejected because unfinished drafts could be accidentally tested or shipped.

## P01 continuation — 9 November 2026

Continuation began 17:08:44 São Paulo, deadline 17:53:44. The coordinator used clean committed baseline `f9b07d8`; no application code or other drafts changed.

The actual local path is: `request_research` queues a user-owned request; `select_research_sources` reads saved preferences, matches registry sources, and saves their selection only if the preferences timestamp still matches. `collection.configured_targets` reads persisted selected sources across active accounts. `dispatcher.dispatch` chooses a source owner and dispatches v2 sources through `ingestion_dispatch.dispatch_source` to `request_listing`. Listing commits records and admission work; `admit_record` checks the record and creates/updates a workspace before owned inventory. Inventory schedules a fetch; `ingestion_fetch` calls `request_handoff`, `materialize_resource` schedules owned association work, and `worker.process_job` routes `ingestion_reconcile` to `reconcile_pdf`. Association checkpoints request page facts through `request_page_facts`; `extract_page_facts` retains facts; `dispatch_workspace_projections` schedules `project_workspace`, which calls `publish_workspace`. The trace describes local source, not deployed v2 execution.

`job_queue.enqueue` calls `routed_payload`; job checks use `verify_job_routes` / `guard_routes`. `source_owner` blocks a mismatched configured shared/source route. Thus compatibility code can create legacy work when legacy owns the resource route, and the local v2 code contains explicit ownership fencing. This trace is not an exhaustive proof that every legacy mutation is fenced; integration tests and cutover gates remain mandatory.

Read-only live query returned `route modes: []` and `shared routes: []`; the active deployed compatibility release is not configured with v2 route rows. No live queue writes or services were changed. This does not prove source completeness or validate untested callers.

P01 task routing after trace: A01 scope/typed listings, A02 pagination/budgets, A03 gazette indexing, B01 ownership/identity, B02 amplification/fencing, B03 CPU fairness, B04 projection/lifecycle are verification-first: no new defect was reproduced for those cards during P01. M01–M04 address the confirmed broad-retirement gap recorded above. Existing test suites for those cards are `test_ingestion_listing`, `test_ingestion_admission`, `test_ingestion_gazette`, `test_ingestion_contracts`, `test_ingestion_extraction`, `test_ingestion_admission_pool`, `test_ingestion_facts`, and `test_ingestion_projection`; each owner must assess missing cases against their full card, not infer complete coverage from filenames.

Prepared-runtime commands used the pre-existing `dentro-ingestion-v2:test` image and a fresh temporary PostgreSQL container isolated on `dentro-ingestion-v2-test`. The first command mounted the clean coordinator worktree and ran `python -m unittest test_ingestion_queue_manifest test_ingestion_listing -q` with `PYTHONPATH=backend:backend/tests`, without a PostgreSQL URL. Result:

```text
Ran 43 tests in 9.330s

OK (skipped=22)
```

The same command with `DENTRO_TEST_DATABASE_URL` pointing at the isolated PostgreSQL database produced:

```text
Ran 43 tests in 19.567s

OK
```

These use fixtures, not a live crawl. The old host Python failure remains an environment limitation, resolved for this check by the prepared image. No GPU workload was run. The strongest alternative, assuming live coverage from passing fixture tests, is rejected because fixtures cannot establish which real sources were enumerated.

A second bounded prepared-runtime command used the same isolated PostgreSQL URL and ran `timeout 180 python -m unittest test_ingestion_contracts test_ingestion_extraction test_ingestion_admission_pool test_ingestion_facts test_ingestion_projection -q`. Its result was:

```text
Ran 148 tests in 163.729s

OK (skipped=1)
```

The output did not identify the skipped test because quiet mode was used; therefore its identity is unverified. The suite contains an optional Docling/artifact-path skip, but that has not been proven to be this skip. The ephemeral PostgreSQL container was stopped after the tests. No existing container was stopped or started.

**P01 status: complete for the requested trace and task routing**, at 17:12:52. This does not complete A01–B04 or prove all ownership paths, end-to-end browser behavior, national coverage or production readiness. Future task owners must perform their own full acceptance checks. P00/P01 did not deploy any application changes.
