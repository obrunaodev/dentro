# Verification of the official edition calendar

On November 26 the candidate started on iaia with the scoped government directory and publication dates. The Goiás directory links to the state Diário. The publisher's page advertises a same-origin calendar script that supplies a date endpoint and a PDF endpoint. Dentro requested both directly, kept the dated JSON, and matched each original by issuer, printed date, edition number, page count and supplement marker. [Goiás government directory](https://agencia.go.gov.br/diario-oficial-do-estado-de-goias/) · [Evidence and HTTP origins](evidence/state-calendar-qualification-20261126.json)

| Publication date | Verified originals | Evidence after page screening |
| --- | --- | --- |
| Nov 26 | Edition 24.913, 42 pages | 23 potential act pages. All 42 pages passed the screening check. |
| Nov 25 | Edition 24.912, main issue and supplement, 74 pages | 37 potential act pages. The supplement's pages 1–3 and main issue page 71 need further extraction. |
| Nov 22 | No issue | The publisher returned the requested date, its explicit absence message and an empty edition list. |

A page lead still needs an identified official act, an eligible concurso and verified parentage before catalog delivery. These receipts apply to the Goiás state Executive. The separate Goianápolis procurement published in this Diário verifies that specific document and publication date.

The narrower protocol reader preserves original dates, IDs and supplements without executing scripts. A rendered browser could cover additional platforms at higher cost and would still require the same independent PDF identity checks. The regression tests cover replay, an empty date, a conflicting ID, wrong page count, substituted supplements, repeated PDF bytes and messages from another date or origin. [Reader](../../../rebuild/listings/source_issue_calendar.py) · [Regressions](../../../rebuild/listings/test_source_issue_calendar.py)

The stable reader and discovery worker were deployed on iaia. The normal registry retained one source after repeated qualification. The normal scheduler retained one repeating job after replay, first observed November 24–25 on its own, and completed its retry. The original partial receipt remains in PostgreSQL. Its November 24 main PDF had an adjacent legal citation on the cover which was mistaken for a second printed edition number. The corrected check reads the masthead or standalone edition-number line.

The November 24 source correction reused all five archived responses with networking disabled. It verified the main issue (69 pages) and supplement (5 pages), retaining one font-metadata diagnostic and 39 candidate pages. Main page 69 and supplement page 5 remain held. Across November 24–26, the five verified originals contained 190 pages. Six page screenings remain unresolved. The next scheduled observation was set for November 27 at 16:12:01 Brasília time. [First unattended receipt, both corrections and deployment verification](evidence/state-calendar-production-20261126.json)

The November 22 negative was replayed after deployment with external access disabled. The production day checkpoint records `checked`, `verified_no_edition`, the exact date and the retained hashes of the publisher's index, calendar script and portal. It contains zero editions, acts and gaps. Wrong-date responses and ordinary empty HTML remain blocked by the scoped reader. [Production day and deployment receipt](evidence/explicit-empty-calendar-20261126.json)
