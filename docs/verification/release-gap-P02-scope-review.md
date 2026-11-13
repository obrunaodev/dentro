# P02 recheck — shared PDF permission scope

Started 13 November 2026 at 20:08:32 UTC; deadline 20:53:32 UTC. Base `93e1154`, initially clean. **P03 was not started:** review reproduced a remaining P02 defect, so this task followed the instruction to repair the previous phase first. Earlier drafts and receipts remain unchanged.

## Confirmed defect

P02's `_permission_current` enumerated associations by PDF digest and source, then accepted any currently valid association. That established that the bytes had some official permission, but did not establish permission for the concurso being published.

A real admission fixture created two distinct workspaces, edital 1/2026 and edital 2/2026, pointing to the same URL/bytes. After publishing the first, its grants were revoked while the second retained a current grant. `public_records()` still returned the first concurso. The baseline diagnostic reported:

```text
Ran 1 test in 0.879s

FAILED (failures=1)
```

The failing assertion was `another concurso grant authorized the revoked concurso`. This is an actual backend reproduction, not a predicted risk or a browser/production observation. The original P02 tests covered one owning workspace and did not cover this permission-sharing case.

## Repair

The publication transaction now supplies the institution and edital identity from the assessed opportunity. Current reads supply that identity from the retained opportunity. The legacy guard matches it against confirmed existing canonical workspaces using the project's existing notice-number and issuer-name normalization. Distinct canonical institutions with an ambiguous same-name/number match are not guessed between.

A permission must also match the actual owned unit. A whole PDF cannot borrow an isolated act's grant. An isolated act without an explicit unit binding cannot assume whole-document permission. For a bound isolated act, the guard reuses `isolated_act_pages` to check the supplied text against the committed owned line ranges; it cannot copy text from the neighboring act or expand to the whole physical page. The existing immutable-resource resolver also confirms that the association's pinned bytes are the classified bytes.

The existing `require_resource_permission` still decides whether the matched association has a current grant. This preserves independent current grants for the **same** concurso/unit while refusing unrelated grants for the same file. No v2 ownership algorithm, admission identity allocation, policy threshold, queue protocol or schema was modified. Missing or ambiguous scope is withheld, not replaced with a host-level or filename-based guess.

The longer permission function deliberately retains source fencing and matched-association checks in one transaction flow; identity filtering and owned-page checks are named helpers. There is no new model, parser, source-specific exception or dependency.

## Regression coverage

New tests use real admission, shared download/materialization, current page decisions and grants. They execute on SQLite and PostgreSQL:

- Revoking the subject's grants cannot borrow the other concurso's active grant.
- Revoking only the unrelated concurso leaves the subject visible.
- Revoking one independent origin for the same concurso leaves its other valid grant usable.
- Missing identity, a different institution, an unknown edital or the wrong unit cannot select a grant.
- Ambiguous canonical issuer identity fails closed.
- A correctly bound isolated act remains usable, while neighboring-act text and whole-page widening are refused.

The focused scope run passed 10 cases before the ambiguity cases were added; the complete final regression selection includes all new scope cases, the existing P02 commit/reader cases and the existing catalog suites. Final counts, duration and byte-matched source hashes are in the companion JSON receipt. These tests establish the repaired boundary, not nationwide coverage or original-edition model accuracy.

## Runtime and preservation

Only the task-owned local client/database were used: prepared CPU image `5d403422ca9a`, isolated PostgreSQL image `dc638cdfb3aa`, no exposed port, no external network route or GPU. Client: 2 CPUs/2 GiB; DB: 1 CPU/1 GiB/768 MiB tmpfs, with its temporary WAL bounded at 64/32 MiB. Existing application containers, services on iaia, GPU settings, other drafts and live data were not changed. No packages or images were added.

The actual runner is `docker start -a dentro-p01-20261113-probe`, loading:

```text
test_legacy_publication_scope
test_legacy_publication_commit
test_legacy_validation_readers
test_pdf_refresh
test_progressive_publication
test_validation_requirement_loss
test_ingestion_workspace_text
test_document_validation_status
```

It then loads the two existing catalog-projection suites under their non-progressive compatibility setting, as documented in P02. The repair/current reader group uses progressive publication enabled. Test-only native fixture extraction uses `DENTRO_PDF_LAYOUT=0`; the race itself must not launch extraction, OCR or inference. There are no new runtime permissions or skipped PostgreSQL requirements.

Private raw logs and execution hashes are under `/Users/bruno/.local/state/dentro/p02-review-20261113`; the reused wrapper is in the task-private P01 directory. No original report or production database was edited. Source hashes are checked after final execution, and task runtime shutdown is recorded in the final receipt.

Strongest alternative: accept any approved grant on identical bytes because storage is deduplicated. Rejected because permission belongs to an institution/concurso/unit, while identical bytes establish only shared storage identity.

## Final verification

```text
Ran 162 tests in 172.261s

OK
Ran 16 tests in 2.483s

OK
Ran 2 tests in 3.734s

OK
```

**180 tests passed, zero failures/errors/skips.** The first two groups ran against frozen application source. Only one test method (inherited into SQLite and PostgreSQL classes) was then added to verify refusal of a first catalog insert; those two new cases passed separately against identical application bytes. Removing that added method reproduces the main suite’s exact test-file hash. No fixture or existing test behavior changed between groups.

The intermediate full run had two positive unit-fixture failures: the older unit fixture admitted provisional issuers, which is sufficient for extraction tests but not a positive publication proof. The fixture was corrected through the existing real institution discovery/approval helper, then asserted confirmed identity. No permission check was weakened. Earlier failed and focused runs remain private evidence and do not substitute for the final results. P02’s recheck repair is implemented/tested, not deployed; P03 remains unstarted.

The task database and client exited 0; no task container remains running. Other application services and original drafts/receipts were not changed. `git diff --check` and changed-file Python syntax checks passed.
