# V06 — Decision-bound units, facts and continuation

Date: 2026-11-10. Base `b78c378`; isolated branch `codex/page-validation-v06` in `/private/tmp/dentro-page-validation-v06`. Started 16:15:10 -03; completed 16:39:21 -03, before the 17:00:10 deadline. This is backend implementation and isolated verification, without a deployment or browser change. No bare-metal or GPU services were accessed.

## Prerequisite gate

The V05 reader/store gate passed before proceeding:

```text
python -m unittest test_page_validation_readers test_page_validation_store -q
Ran 39 tests in 16.121s

OK
```

## Implemented contract

- Isolated-act reconciliation and reads select the exact required validation policy, candidate and decision. Additive schema version 50 stores those identities in `ingestion_unit_validation_refs`; the existing six-column `ingestion_unit_page_refs` contract remains intact. A changed selection or text requires requalification, rather than silently reusing old line coordinates.
- The act-binding schema is composed by the full platform migration after both ingestion and validation tables exist. The standalone validation-store schema does not acquire a dependency on act tables. Existing PostgreSQL standalone migration tests exercise that separation.
- New-policy fact reads use a shared SQL abstraction, limited to eight current pages and at most eight predecessors. Sparse identity resolution reads at most sixteen pages per query. No parser, OCR or model is invoked to decide whether stored text remains accepted.
- Every new-policy fact pins its own candidate, decision and policy, even when it has no table continuation. Continued tables additionally pin the exact predecessor candidate and decision. Allocation totals retain those identities on both their header and data-page locators. Citations identify the selected decision for their physical page, including inherited table headers.
- Fact writes compare current dependencies again inside the commit transaction. Projection reads/commits and fact-refresh retries use the same decision tokens. Replaced decisions and policies cannot preserve stale facts merely because a legacy Boolean remains true.
- Association ownership, publisher authorization, source routing and job leases remain independent requirements. Valid page text cannot authorize a revoked source. Owned-unit reads expose clipped text and omit full-page layout metadata, which can contain neighbouring acts.
- A failed association read contributes no partial fact batch. A damaged document does not suppress valid facts from an independently authorized document. Reads beginning with the default cursor correctly advance to an act beginning after physical page eight.

The existing reconciliation/commit functions retain their transaction structure because source authorization, association generation, selected-page identities and lease checks must remain within the same atomic operation; the new SQL/range resolution is separated into focused modules.

## Original page 65

The private original PDF has SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`. Retained page-65 text has SHA-256 `d579106d4090aee3d8eb53a42a75d7d1f89a93d7882c36271119f2728843a86e`.

The regression runs the registered validator against the original bytes and retained response, regenerates the positional/independent verification, and checks the real `url_continuation_verified` decision. It then runs the registered facts handler using application credentials and a separately qualified fixture association; the fact record retains the exact decision and document digest.

Source attribution in this fixture is synthetic. Page 65 contains unrelated administrative notices: its stored fact record correctly contains no concurso roles or lifecycle events. This proves validator-to-facts integration without inventing concurso facts; it does not prove official act ownership, full-edition segmentation or catalog admission.

## Regression coverage

The new test module covers SQLite and PostgreSQL for mixed native/layout/OCR/vision units, shared-page boundaries, later physical-page reads, stale text/decision/policy rejection, continued-table citations, source revocation, independent-document survival, eight-page worker continuations, duplicate work avoidance and a decision change between the read and commit transactions. The original-PDF worker test additionally exercises separately provisioned PostgreSQL validator/application roles.

A focused run before the final migration adjustment reported:

```text
python -m unittest test_ingestion_validated_pages -v
Ran 21 tests in 32.294s

OK
```

The combined integration and compatibility run, after the migration correction, reported:

```text
python -m unittest test_ingestion_validated_pages test_ingestion_units test_ingestion_facts test_ingestion_fact_refresh test_ingestion_table_continuation test_ingestion_projection test_page_validation_readers test_page_validation_store -q
Ran 168 tests in 211.541s

OK
```

That run had no skips. After the final allocation-citation addition, the focused final run reported:

```text
python -m unittest test_ingestion_validated_pages test_ingestion_allocation_tables -q
Ran 27 tests in 29.272s

OK
```

No tests were skipped. Python syntax parsing and `git diff --check` passed. The 18-path dirty/untracked inventory in the main worktree was unchanged. Only the isolated V06 files listed below were edited. The disposable PostgreSQL container and verification network were removed after the final run.

All private-evidence and PostgreSQL inputs were supplied; none of these 21 tests was skipped. Tests used the existing CPU image, existing model volume and a disposable PostgreSQL container, with GPU visibility disabled. No packages were added.

The initial broader run exposed a real standalone PostgreSQL migration dependency, corrected by separating `UNIT_SCHEMA`. Four other errors were admission-pool contention caused by running two verification suites simultaneously against one database; the final combined suite runs sequentially. The PostgreSQL placeholder error caught by the first targeted run was corrected by parameterizing the continuation text pattern.

## Scope boundaries

V07 still owns gazette indexing and whole-document workspace/chat adoption. V08 still owns durable outbox-driven invalidation and replay; this phase fences stale references/facts and integrates the existing refresh path, without claiming that downstream automatic replay is complete. V09 owns bulk legacy migration. Documents without an explicit required policy retain their tested legacy path. The facts worker completing its currently accepted inputs does not mark a shared edition complete. No original-edition, browser, production-copy or rollout gate is claimed.

Strongest alternative: keep independent Boolean quality checks in unit and fact consumers. Rejected because they can disagree with the trusted validator and repeat the page-65 acceptance conflict.

## Files

- `backend/app/ingestion_unit_validation.py`
- `backend/app/ingestion_validated_facts.py`
- `backend/app/ingestion_units.py`
- `backend/app/ingestion_facts.py`
- `backend/app/ingestion_continuation_context.py`
- `backend/app/ingestion_fact_refresh.py`
- `backend/app/ingestion_projection.py`
- `backend/app/page_validation_schema.py`
- `backend/app/page_validation_store.py`
- `backend/app/platform_schema.py`
- `backend/tests/test_ingestion_validated_pages.py`
- This receipt.
