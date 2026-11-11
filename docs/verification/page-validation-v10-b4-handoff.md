# V10-B4 frozen handoff

**Historical checkpoint:** resumed implementation and scoped verification are recorded in `page-validation-v10-b4.md`. The execution/cache gaps below have been addressed; original page-22 numeric validation still blocks source qualification. The frozen details below are preserved as history.

**Paused at the user's request. B4 is not finalized or deployed.** Work is isolated on `codex/page-validation-v10-b4`, based on B3 `b0a0cb5`, in `/private/tmp/dentro-page-validation-v10-b4`. Main-workspace drafts and bare-metal services are untouched. No GPU was used. The disposable local PostgreSQL container is stopped before yielding.

The 45-minute session began 2026-11-11 00:45:03 UTC; about 18 minutes elapsed before disconnection. Do not restart implementation by rereading the whole chat.

## Implemented so far

- `pdf_internal_links.py` reads direct internal XYZ destinations from pinned original bytes. It validates source rectangles, target coordinates and document/page bounds. It classifies ambiguous/action/external forms without fetching them. Coordinate extraction is CPU-only, cached and bounded by time, pages, annotations and label length.
- `ingestion_acts.py` separates declared annex headings from the preceding act. It retains bounded references, original locators, source-label uniqueness and PDF link receipts. Missing link evidence cannot grant ownership. Unrelated intervening publications do not inherit the annex.
- `ingestion_annex_relationship.py` requires a unique parent, canonical number/year, compatible issuer context, source reference within owned boundaries, unique labels, matching PDF destination and target label. Split link fragments are joined only for the same destination; competing targets and unsupported overlapping actions fail unresolved.
- `ingestion_annex_index.py` attaches metadata for explicitly configured readers and resolves completed annexes. Parent searches are limited to current-generation acts with actual annex references, not every administrative act.
- `ingestion_gazette.py` retains the separate annex unit and rechecks parent/page evidence before committing. It requeues existing parent admission when an annex arrives in a later batch.
- `ingestion_annex_inventory.py`, `ingestion_inventory.py`, and `ingestion_permissions.py` give the annex a separate unit/grant in its parent's existing workspace. They recheck source authority, current parent proof, raw revision and selected page evidence; no second concurso is created.
- Source config supports an explicit `annex_start_pattern`; the new JSON overlay is disabled and pinned to the B3 recipe. No institution-specific Python condition was introduced.

## Verified results

Full targeted run used the existing CPU image, a disposable PostgreSQL 16 container, and the original private source captures mounted read-only:

```text
python -m unittest test_pdf_annex_relationship test_ingestion_annex_inventory \
  test_ingestion_multiline_acts test_page_validation_official_recipe \
  test_ingestion_gazette test_ingestion_gazette_cpu

Ran 95 tests in 45.778s

OK
```

Both original-source checks ran, with no skips or expected failures. The original PDF's two page-62 annotations resolve to page 67; the new reader reproduces both label fragments and the target label, with exactly one source occurrence. The target contains the schedule heading. This is original **metadata evidence**, not a successful current-policy original-edition catalog replay.

Tests cover direct links, rectangle/destination bounds, changed bytes, ambiguous/external actions, multiple destinations, duplicate references/rectangles, wrong notice/issuer, missing reference, multi-page annexes, same-workspace inventory, late-batch re-admission, source revocation, replaced PDF and changed parent proof on SQLite/PostgreSQL.

After extracting the bounded reference-retention helper from the main parser loop, a final small run passed:

```text
Ran 21 tests in 0.066s

OK
```

`git diff --check` passed. The full 95-test run predates that behavior-preserving helper extraction; rerun the relevant database tests before finalizing.

## Required review / remaining work

1. **Resolve the execution-supervision integration before calling B4 complete.** `attach_internal_links` currently launches the metadata child through `_bounded_output` with a 30-second timeout. It runs inside gazette indexing, but is not recorded by `run_controlled_process`. In an all-cache indexing turn, `index_edition_cpu` could therefore claim the turn launched no process even though the metadata helper launched one. Existing pool tests do not exercise an annex-configured all-cache turn. Add that regression and put metadata work under an accurately recorded, admitted CPU turn, or persist/reuse metadata collected by the already supervised extraction child. Inspect the existing turn/process lifecycle before choosing; do not blindly launch a second process under a finished receipt. Keep cache hits from repeatedly scanning the PDF.
2. Finish original parent-to-annex integration verification. The original metadata is proven, but there has not been a complete original-page ownership/grant replay. Current validation still rejects page 22's retained OCR with `numeric_occurrence_missing` (B3 report). Do not create accepted decisions or weaken validation to close this gate. Clearly separate any conditional parser fixture from production-quality evidence.
3. The disabled B4 overlay inherits B3's OCR-specific opening regex. Original Poppler raw text prints `EDITAL Nº 1 – ...`; OCR prints `EDITAL Nº1- ...`. If using raw text for the conditional boundary check, generalize only the **new B4 recipe's** whitespace/dash expression and test it; do not modify the prior B3 receipt/JSON. This is configuration, not a holder-specific parser condition.
4. Review malformed/unsupported PDF cases and resource limits. Named destinations and action dictionaries remain explicitly unsupported. Rotated/cropped geometry is rejected. A target label currently has a narrow coordinate band, so wrapped target labels may remain unresolved; do not widen ownership to a whole page.
5. Verify the new separate unit through normal materialization/reconciliation and its page references if feasible within the next timebox. Grant creation/current permission are tested; no full original facts/chat replay is claimed.
6. Rerun focused tests sequentially on one disposable PostgreSQL instance, inspect the complete diff, write the final B4 receipt, and commit only B4 files. The two old annex gates now explicitly assert fail-closed separation without metadata; the new positive database tests prove ownership with actual fixture PDF annotations. Do not present those old gates alone as ownership proof.

## Runtime and protected state

- Existing image: `dentro-ingestion-v2-cpu:test`; no packages added.
- Original captures: `/private/tmp/dentro-v10-b-evidence` (read-only).
- Original page-22/page-62 validation proposals: `/private/tmp/dentro-b3-evidence`.
- Temporary PostgreSQL container: `dentro-v10-b4-postgres`, created only for these tests; stopped on pause. It used no host port and password `validation-test` solely for disposable tests. Inspect its IP if recreated; do not assume the old `172.17.0.2`.
- The main workspace `/Users/bruno/projects/dentro` has the same 18 pre-existing dirty/untracked paths. Do not merge, clean, reset or edit those drafts.
- No source was activated and no bare-metal/Cisca/BH Maps/GPU service was changed.

## Alternative considered

Appending the annex to the previous act would simplify storage but misassign material after unrelated intervening publications. A separate unit with a digest-bound relationship preserves provenance and lets existing permissions, validation and materialization remain responsible for access. Supervision integration still needs the correction described above.
