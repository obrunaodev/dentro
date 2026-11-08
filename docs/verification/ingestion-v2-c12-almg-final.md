# C12 ALMG owned-act replay

**Latest outside-entry assessment:** [Receita and CGU evidence](ingestion-v2-c12-outside-assessment.md). The expanded comparison fails on the historical active CGU authorization.

**Latest CEFET result:** [official evidence and exclusion replay](ingestion-v2-c12-cefet-754.md); earlier CEFET status below is historical.

The ALMG case passed an isolated CPU processing replay at the frozen
6 November 2026 clock: `Ran 1 test in 55.794s` / `OK`.
The official consolidated opening PDF was hash-verified, extracted and processed
into 31 role-scope facts, including the two IT specialties 204 and 205. A separate
original official gazette PDF was indexed; the bounded page-6 act was admitted
and granted as an isolated owned resource, then processed into facts and projected
into the same workspace. Its homologation resolves to 11 explicitly named roles,
including both IT specialties, with opening-role and act evidence retained.

The authenticated catalog excludes the contest with `registration_closed`.
The act finalizes only the 11 named specialties; this evidence does not prove that
the whole concurso was homologated, so the workspace is not marked globally
`finalized` on that basis. The replay asserts the role-scope count, both IT role
identities, scope evidence, and the catalog decision.

The source registry, approved reader and listing transports are simulated in a
disposable SQLite database. The gazette recipe used for the replay is a fixture,
not an automatically discovered or deployed source configuration. The run stops
additional PDF repair work once its specified relevant role facts are available;
it does not establish that every one of the opening PDF's 210 pages completed all
repair stages. Gazette indexing stops after the first batch containing the act,
so it does not establish completeness of the entire 40-page edition. The
result verifies this processing path, not live nationwide coverage.

General fixes in this continuation:

- A vacancy table with a specialty/code column and total-vacancy column can
  request bounded layout and produce distinct cited role facts.
- A partial act's complete list of explicitly named and coded roles resolves
  against current owned opening facts; missing, duplicate, excluded, or
  location-restricted identities remain unresolved.
- Projection retains scope-only facts from other specialties, which are needed
  to verify that the act's entire coded list is known. Those specialties are
  not thereby classified as IT roles.

The strongest alternative, finalizing the whole competition based on the act's
heading, was rejected: the act expressly limits the result to named specialties.
C12's frozen comparison remains incomplete because CEFET 754/2026 is unresolved.
No deployment was performed. The original official source captures, test fixture,
replay and per-case observation are retained alongside this report.

Focused regression verification in the existing isolated CPU runtime:

```text
Ran 65 tests in 27.802s
OK
```

The report consistency and frozen-comparison suites also passed: respectively
`Ran 3 tests in 0.012s`, `OK`, and `Ran 12 tests in 0.039s`, `OK`. These passing
tests do not change the comparison's incomplete status for CEFET.
