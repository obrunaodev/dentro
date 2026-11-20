# November 20 crawler checkpoint follow-up

## Câmara daily acquisition

The federal legislative portal used one shared request budget for a two-day observation. It now uses the existing PostgreSQL checkpoint per publication date, keeping the same source identity and its official roots. A new run-identity version applies to affected plans, so old two-day observations remain readable and cannot be mistaken for completed per-day work. Unaffected plans retain their existing identity.

A live iaia replay in an isolated container read all 26 Câmara supplement volume slots on each of November 18 and 19. Federal legislative coverage is still partial. Both dates reported an incomplete Câmara recruitment archive, a Senate journal in preparation, and unqualified additional channels. Separate dates avoid raising the request cap and allow completed dates to survive interruption.

An isolated PostgreSQL 16 test applied all 149 iaia migrations. The first scan wrote one date and left the other pending. The resumed scan used the same run ID, reused the first date and wrote the second. The focused test command returned `Ran 36 tests in 0.300s` and `OK`.

## Archive discovery and date coverage

The earlier replay checked 104 previously missed members and found archive routes for eight. Four were in the MG directory, three in the oversight directory and one in the judiciary directory. The remaining 96 break down as BH executive 40, MG executive 27, federal executive 17, oversight 11 and judiciary one. These are member checks, not missing concursos.

- **BH executive:** 39 of the 40 original failures retained only the institution landing page in the generic archive walk. PBH already has a shared recruitment reader, but a member qualifies only through its official archive link and an exact publisher department option. Treating the central index as proof for every member would overstate coverage. Verify the directory-to-central-index relationship and coverage for excluded departments separately.
- **Federal and MG executive:** Some retained archive walks hit HTTP 404 or 403. A separate source check found that FAPEMIG's current page states that no concurso is underway and links its historical records to the MG transparency portal. That is a point-in-time statement and an official referral, not proof of November 18–19 publication coverage. DER and TJMG returned 403 through the independent web check and the Ouvidoria request timed out.
- **Judiciary and oversight:** TRF5 serves a searchable interface whose landing page alone cannot prove a complete date inventory. The remaining judiciary member had an out-of-scope archive redirect. Oversight includes a separate Piauí Diário; discovering that page does not certify the dates or prove coverage of the recruitment portal.

No new date-coverage verdict was assigned to the eight routes. A full blind comparison of acts, attachment processing and catalog entries still requires an independent expected set for the replay dates plus an isolated delivery target. No production scheduler, service configuration or catalog data changed.
