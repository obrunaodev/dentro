# A01 — account scope and listing records

Status: complete for bounded A01 checks. Owner: source agent. Base `3629438`. Started 2026-11-09 17:54:20 America/Sao_Paulo; deadline 18:39:20. No deployment or GPU/service change. Private isolated PostgreSQL test container was stopped afterwards.

## Reproduced and fixed

`reference_data.source_directory` rejected any source with `workplace_states` disjoint from the account's selected states, including federal publishers. A source-level state hint cannot prove where each future federal concurso offers workplaces. A test using an existing federal dataset entry and an added different-state hint failed before the fix:

```text
Ran 1 test in 0.092s

FAILED (failures=1)
```

The source directory now preserves federal publishers regardless of that optional hint; subsequent evidence-based opportunity workplace filtering remains unchanged. The existing nonfederal source hint condition remains unchanged. The supplied repository search found no actual seed use of `workplace_states`, so this demonstrates a conditional defect, not that it explains an observed missing live concurso.

Scope tests also verify valid federal/municipal power pairs, municipal judiciary marked not applicable, different account research selections preserved independently, generic-role admission, and navigation classification with existing source tests. These use fixtures, not live publisher enumeration, and do not prove every nationwide source or downstream workplace case is covered.

## Verification

Prepared image `dentro-ingestion-v2:test`, mounted this worktree, `PYTHONPATH=backend:backend/tests`:

```text
python -m unittest test_reference_data -q
Ran 11 tests in 0.433s

OK
```

```text
python -m unittest test_reference_data test_research_workflow test_regions test_ingestion_listing test_ingestion_institution_hierarchy.InstitutionHierarchyParserTest test_ingestion_admission -q
Ran 127 tests in 23.715s

OK (skipped=44)
```

An isolated PostgreSQL run of the same test modules before the final additional nonfederal regression test produced:

```text
Ran 126 tests in 53.556s

OK
```

The final additional nonfederal test was included in the subsequent SQLite run. No package was installed. `git diff --check` produced no output.

The strongest alternative is retaining the federal source hint filter and relying on institution headquarters. Rejected because a federal publisher can disclose positions elsewhere in a future edital; actual workplace filtering belongs after concurso evidence is processed.
