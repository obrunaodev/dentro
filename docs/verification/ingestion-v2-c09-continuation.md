# C09 continuation — verified CGU handoff and event discovery

Starting commit: `d6fee7a`. Changes are isolated in `codex/c09-real`; the shared worktree and its unrelated drafts were not changed. The application was not deployed and production data was not modified.

## CGU evidence chain

The retained original CGU institution page and the original DOU article now pass through the actual inspection, admission, container, organizer acquisition and event listing workers in an isolated replay. The institutional page places the DOU article and declared organizer in the same paragraph. The relationship is accepted only when the exact article has a current authorized gazette grant, retained bytes, a verified issuer and a confirmed matching edition. The article has SHA-256 `dde43b2bd240fc6368e3c87fcc288572b611a2e8dea8165a6439898f3053bfda`; its original retained bytes are in [the gazette capture](ingestion-v2-c09-cgu-gazette.json).

The test uses actual institution, gazette and organizer content, but the institution's registry approval and database rows are isolated fixtures. The network and browser results in this replay are supplied by retained captures. The code does not add an institution-, bank- or edital-specific branch. Changed or unavailable parent evidence blocks the relationship; a wrong article URL or an extra ambiguous link does not create an organizer. When the institution page is inspected before the matching gazette article is ready, a bounded dispatcher can recheck its archived page later without downloading it again. Older incomplete inspections without paragraph metadata are reparsed from their retained bytes and compared with their original result before the new proof is accepted.

For a verified organizer edge, the acquisition worker can now derive a finite event recipe from a unique denied browser request, a literal endpoint in a same-origin application script and an exact event/API capture. It infers fields only when filenames, titles, dates, route and rendered content agree. It keeps the page, script, DOM and API evidence; it does not grant the API host or use a model. The selected institution's dispatcher can activate a fresh exact organizer route and schedule the event without asking the user for its address. Existing legacy, explicitly paused or unverified routes are not silently switched.

A separate live, CPU-only, isolated browser/collector probe ran the new automatic discovery against both official event pages, with a synthetic parent authority and no database or production services involved. It reported:

```text
{"route": "cgu_26_affc", "pointers": ["/arquivosEdital"], "counts": [10], "current_event_map": 1}
{"route": "tce_mg_25", "pointers": ["/arquivosEdital", "/arquivosGabarito"], "counts": [32, 42], "current_event_map": 1}
```

The CGU worker replay joins the automatically configured event to the original workspace and creates five PDF grants. It also checks that tampering with the archived gazette article or revoking its authority fences those grants. HTML variants remain retained as observed links rather than downloaded by this path.

## TCE-MG observation

A live exact-event capture on 2026-11-07 contained 32 edital variants and 42 answer-key variants. The new finite recipe supports both lists when they have the same unambiguous fields and distinct literal DOM links, with a maximum of four lists, 64 rows per list and 128 rows overall. The [capture](ingestion-v2-c09-tce-capture.json) and [transport receipts](ingestion-v2-c09-tce-transport.json) are retained. This is one event at one time, not proof of complete institutional or nationwide coverage.

The exact PDF linked by the organizer, [Portaria de homologação](https://cdn.cebraspe.org.br/concursos/tce_mg_25/arquivos/D66F2734C9E669CAEB797BCE1463C0A6EC6947F4901DF680CFA361C4CE991174.pdf), states that the definitive result of TCE-MG Edital 01/2025 is homologated. Its original bytes and digest are in [the homologation receipt](ingestion-v2-c09-tce-homologation.json). Under the requested catalog rules this edition is finalized. The TCE institution-to-organizer relationship itself was not activated or proven by the CGU replay.

## Limits and alternatives

Automatic acquisition currently supports public same-origin scripts under the event's parent path, one exact observed event request, the evidenced numeric cachebuster form and unambiguous fields rendered as headings and literal file links. Other protocols remain blocked with their retained reason. The inferred configuration covers lists observed when the recipe was built; automatically revising an existing recipe if a previously empty additional document list appears remains unimplemented. The source reports its historical enumeration as unverified. This does not establish complete coverage of CGU, TCE-MG or any geographic region.

A broad organizer-host or API-host allowlist was rejected: one organizer serves multiple concursos and a shared host does not prove the current edition or document ownership. Exact links plus independently current gazette and institution evidence provide a narrower authority boundary.

## Verification

The final focused SQLite and isolated PostgreSQL acceptance run reported:

```text
Ran 20 tests in 24.103s

OK
```

The final late-arrival and older-inspection recovery checks on SQLite and PostgreSQL reported:

```text
Ran 4 tests in 10.367s

OK
```

The source-owner, container-reuse, event-capture and related regression run reported:

```text
Ran 82 tests in 192.051s

OK
```

After the final duplicate-filename validation, the focused protocol tests reported:

```text
Ran 14 tests in 0.094s

OK
```

## Regression baseline

A broad isolated SQLite/PostgreSQL run before the final changes reported:

```text
Ran 203 tests in 312.023s

FAILED (failures=2)
```

Both failures were the existing `test_parent_inspection_revocation_fences_download_even_while_organizer_remains_approved` on SQLite and PostgreSQL. The same two failures were independently reproduced on the unchanged starting commit `d6fee7a`:

```text
Ran 2 tests in 3.205s

FAILED (failures=2)
```

They expect a `RouteChanged` exception; the previously documented baseline observes a superseded result with no network call. These unrelated tests were not changed.
