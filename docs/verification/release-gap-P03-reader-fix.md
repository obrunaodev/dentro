# P03 follow-up — Missing native page in reader fixture

Baseline `78d9e23`; initially clean worktree `codex/v12-pdf-fallbacks`. Started 2026-11-13 21:35:46 UTC; deadline 22:20:46 UTC. Scope: investigate the additional reader failure and repair its demonstrated prerequisite defect. P04 is not included.

## Finding and evidence

The recorded failure occurred in `LegacyReadersTest.test_current_selected_text_survives_false_legacy_flags_and_missing_processing`, before the test changed legacy flags or called a reader. Its `prepare_document` fixture attempted to select native pages 1–3, but `select_pages` could not find an expected `document_page_versions` row. Subscript access on that missing row raised `TypeError`. This was not an observed case of a reader returning rejected or stale text.

Both that fixture and the legacy commit fixture ran at most three immediate extraction claims. They stopped if a claim returned no job, then unconditionally selected the expected native pages. A queue with no job due **now** is not necessarily a completed workflow: existing admission contention can defer work; bounded CPU turns can also checkpoint fewer pages than a later stage needs. The fixture never proved its prerequisite before creating validation selections.

Natural replay before the repair passed 10 focused cases on current code, 40 focused cases on unchanged `0392ddf`, and two complete reader suites (76 cases) on current code. Therefore, the precise spontaneous scheduling/process event in the earlier failure was not captured and is not claimed as established.

The defective prerequisite was reproduced deterministically on unchanged `0392ddf`: process the real preview page, schedule the existing continuation in the future, then execute the old three-claim setup and select pages 1–3. The continuation remains queued; pages 2–3 are absent; selection produces the same missing-row `TypeError`. The private `reader-deterministic-red.json` records the retained native page and queued continuation. No extraction response or internal pure function was mocked for this reproduction; only the external PDF download uses the existing fixture boundary.

This establishes a real setup bug and a supported way to produce the observed exception, not a forensic claim about the unrecorded original trigger.

## Repair

The shared test helper `native_fixture.extract_native_fixture` requires the expected native page inventory and physical page count for the exact PDF digest and current extraction policy before returning. It drives the real queue and supervised CPU worker. It respects scheduled availability, retains partial checkpoints and never resets attempts, revives terminal jobs or creates validation decisions itself.

The wait/progress budget is 20 seconds, checked between supervised turns, and at most 32 claimed turns; tests can choose smaller bounds. Each active CPU turn retains the existing independent supervisor deadline. A terminal queue or exhausted helper budget fails explicitly with missing pages, physical page count and bounded queue diagnostics. Temporary queue emptiness does not authorize selecting nonexistent pages.

The document-progress/legacy-reader fixture and the legacy publication-commit fixture use the helper. Both now compute the expected PDF digest from their downloaded fixture bytes and pass that identity explicitly to `select_pages`, rather than asking it to choose any stored digest.

No application reader, extraction implementation, validation decision rule, migration, ownership check or publication algorithm was changed. This is a verification repair, not a new production extraction feature, browser feature or deployment.

Strongest alternative: increase the fixed three iterations. Rejected because another queue delay or smaller batch can still exceed that guess, and it would not prove completion or distinguish terminal failure. Accepting raw legacy text when selected evidence is missing would also violate the existing validation contract.

## Regression coverage

The ten new cases run on SQLite and PostgreSQL:

- A preview followed by a scheduled continuation survives three empty immediate claims; processing subsequently completes and current approved text remains readable despite false legacy flags and absent processing metadata, without read-time extraction.
- A six-page PDF with the persisted native batch size set to one requires six real CPU turns and retains all pages.
- A terminal job fails with its reason and is not recreated or executed.
- A wait-budget failure leaves scheduled work and its attempt count intact.
- A turn-budget failure retains the completed preview page and reports the remaining pages.

The targeted run passed all ten cases. The final combined suite and exact source hashes are recorded below and in the companion JSON receipt.

## Preservation and limits

Only the existing task-owned local CPU client and disposable PostgreSQL container were started/reset. There was no GPU access, external network route, package installation, live data change or application-service restart. Other drafts and previous receipts remain unchanged. Raw evidence is under `/Users/bruno/.local/state/dentro/p03-reader-20261113`, with the deterministic reproduction also stored in the task-private P01 mount.

The ten inherited failures documented in P03 are outside this repair and are not relabelled as fixed. A passing reader/commit suite does not establish nationwide coverage, deployment readiness or completion of historical backfill/reassessment.

## Final verification

```text
Ran 118 tests in 129.128s

OK
```

Zero failures, errors or skips. Modules: `test_native_fixture`, `test_legacy_validation_readers`, `test_document_validation_status`, `test_legacy_publication_commit` and `test_document_references`. This includes the original failing reader case, both repaired fixtures, all ten new regressions, the PostgreSQL publication races and P03's nineteen reference cases. The application and test files were unchanged during this final run; their hashes are preserved in the JSON receipt.

The task client exited 0 and the disposable database stopped cleanly. Changed Python files parse successfully, and `git diff --check` passes. The repair completed within the 45-minute limit. The demonstrated premature-selection fixture defect is closed for these acceptance cases; this does not identify the original unrecorded transient event or approve the overall release. P04 remains unstarted.
