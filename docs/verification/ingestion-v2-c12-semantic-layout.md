# C12 continuation: IFMG now reaches the active API

The original IFMG PDF now passes the acceptance chain on SQLite and PostgreSQL.
The corrected API result is registration open, with a 13 November 2026, 18:00
deadline, cited computing specialties, statutory regime and MG workplaces.
The original PDF bytes and checksum are unchanged. No catalog row was inserted.

## Changes

Readable text quality and semantic completeness are separate. A native page with
an aligned vacancy/qualification header but no extracted IT roles can request
layout for that page and its immediate successor. The request is carried in the
owned association's context and advances its ordinary desired generation.
Requests are capped at eight physical pages, deduplicated, and retained through
equivalent producer refreshes. A previously attempted layout page is not
requested indefinitely.

The existing page planner prioritizes these semantic pages while retaining
native cache entries as valid. Accepted layout is preferred when deriving facts,
and its predecessor dependency is pinned. Models run through the existing
supervised CPU worker; there is no new model package, GPU request or queue type.

Headerless tables may inherit an adjacent header only when the preceding table
is a recognized vacancy table, its bottom reaches the page edge, the next table
begins at the top, horizontal extents align, and there is no intervening heading.
Original physical page citations are retained for both the data and header.
An existing missing argument in the continuation-table call was also corrected.

Generic headers for knowledge-area specialties and campus localities are
recognized. Qualification cells are not promoted into job titles. Locality
lists resolve against exact municipality references, preserving ambiguous names
rather than using the institution's address. The acceptance fixture now loads MG
municipalities from the existing reference dataset.

An operative opening preamble explicitly governed by Law 8.112 can establish
the statutory framework; a syllabus or bare unrelated law citation cannot.
Wrapped opening statements are interpreted with normalized whitespace while
their original text remains the citation.

Fact parser revision 17 reparses retained evidence. The approach avoids marking
readable native text as bad merely because a table needs layout interpretation.
It also avoids guessing row ownership from flattened spacing or inserting an
IFMG-specific catalog entry.

## Verified execution

Date/lifecycle regressions: 69 tests passed.

Semantic requests, shared association context, table parsing, employment and
page-fact regressions, including PostgreSQL:

```text
Ran 58 tests in 23.385s

OK (skipped=2)
```

The two skips were optional Docling integration tests in the lean test image.
The actual Docling runtime was exercised separately in the complete acceptance
runs below.

SQLite, original complete PDF through CPU extraction/layout/facts and
authenticated catalog publication:

```text
Ran 1 test in 34.952s

OK
```

PostgreSQL, the same chain in a disposable isolated database:

```text
Ran 1 test in 39.962s

OK
```

Both used at most 2 CPU cores and 4 GiB RAM, the existing extraction image/models,
no external network, no GPU devices and a hard timeout. Existing shared services
and GPU settings were unchanged.

The fixture uses synthetic registry/listing transport around an original
official PDF. It certifies that processing chain, not live IFMG discovery or a
nationwide crawl. Its report now distinguishes 116 native pages from 93 accepted
physical pages; the earlier baseline used a raw page-version count under the
accepted-pages label. Layout was retained for pages 5, 8 and 9. Remaining quality
repair does not prevent publishing already established eligibility.

## Current C12 result

The comparison is now `incomplete`, with IFMG in `verified_cases` and no known
missing expected item in the evaluated sample. Missing role-status fields in an
older minimal API capture are now reported as unverified observations, rather
than asserted to be wrong live labels.

C12 is not fully closed: Bacen/ANPD need complete label observations, and
CGU/ALMG/TRF6/EMATER/TCE still need their full case-specific workflow replays.
CEFET 754/2026 remains unresolved pending sufficient official evidence. Items
outside the nine-case sample are not automatically declared false positives.

No application image was deployed and no production database was mutated.
