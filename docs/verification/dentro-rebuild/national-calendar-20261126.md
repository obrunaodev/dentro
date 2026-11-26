# Verification of the official edition calendar

On November 26 the candidate started on iaia with the scoped government directory and publication dates. The Goiás directory links to the state Diário. The publisher's page advertises a same-origin calendar script that supplies a date endpoint and a PDF endpoint. Dentro requested both directly, kept the dated JSON, and matched each original by issuer, printed date, edition number, page count and supplement marker. [Goiás government directory](https://agencia.go.gov.br/diario-oficial-do-estado-de-goias/) · [Evidence and HTTP origins](evidence/state-calendar-qualification-20261126.json)

| Publication date | Verified originals | Evidence after page screening |
| --- | --- | --- |
| Nov 26 | Edition 24.913, 42 pages | 23 potential act pages. All 42 pages passed the screening check. |
| Nov 25 | Edition 24.912, main issue and supplement, 74 pages | 37 potential act pages. The supplement's pages 1–3 and main issue page 71 need further extraction. |
| Nov 22 | No issue | The publisher returned the requested date, its explicit absence message and an empty edition list. |

A page lead still needs an identified official act, an eligible concurso and verified parentage before catalog delivery. These receipts apply to the Goiás state Executive. The separate Goianápolis procurement published in this Diário verifies that specific document and publication date.

The narrower protocol reader preserves original dates, IDs and supplements without executing scripts. A rendered browser could cover additional platforms at higher cost and would still require the same independent PDF identity checks. The regression tests cover replay, an empty date, a conflicting ID, wrong page count, substituted supplements, repeated PDF bytes and messages from another date or origin. [Reader](../../../rebuild/listings/source_issue_calendar.py) · [Regressions](../../../rebuild/listings/test_source_issue_calendar.py)
