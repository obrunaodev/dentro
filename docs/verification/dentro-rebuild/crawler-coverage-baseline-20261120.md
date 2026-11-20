# Crawler coverage baseline — November 20, 2026

Read-only check of the iaia daily scheduler and its checkpoint exports. All 21 enabled range routes recorded an outcome. Ten completed and eleven were incomplete. The daily observation covered November 18–19. These are route results, not publication recall or nationwide coverage.

| Incomplete route | Failing stage and recorded evidence |
| --- | --- |
| BH active recruitment | Lifecycle reconciliation. The joint opening lacks verified current status. The active index also excludes other authorities and powers. |
| BH executive | Member-to-archive discovery. 40 of 48 members returned no archive. Six lacked proof of other publication channels and two lacked date-window proof. The recruitment index also had missing attachment dates and a timeout. |
| Federal executive | Member-to-archive discovery and traversal. Among 40 members, 17 recorded no archive and 22 lacked date-window proof. Other gaps include failed requests and four exhausted scope budgets. Reasons can overlap. |
| Federal labor, DF | Three recruitment notices lack verified identity. Recruitment date coverage, DEJT date coverage and the current normative archive also remain unverified. The legacy normative archive falls outside the window. |
| Federal labor, MG | DEJT administrative channel coverage lacks proof for the additional dates in the overlapping window. |
| Federal legislative | Three Senado journal entries were in preparation. Câmara recruitment and additional channels lack date proof. The supplement reader requires a single-day query. |
| Judiciary directory | Member-to-archive discovery and traversal. Six member walks ended partial or blocked, with two missing archives, transport errors, an out-of-scope redirect and an unqualified notice window. |
| MG active recruitment | Gallery traversal checked 88 galleries. The edition handoff still had 11 unverified PDF identities and one unverified exact opening. The active index does not cover all institutions. |
| MG executive | Member-to-archive discovery and transport. Among 96 member walks, 31 recorded no archive, 18 lacked date-window proof, and 14 had missing or ambiguous homepages. Twelve TLS verification failures were recorded. Reasons can overlap. |
| MG judiciary | The archive reached its page budget and could not verify the document list. The signed PDF required a CAPTCHA and the consultation body date remained unverified. |
| Oversight directory | Member-to-archive discovery and traversal. Among 34 walks, 14 recorded no archive and eight lacked date-window proof. Other gaps include DNS, TLS, HTTP and source-edge verification failures. |

## First repair and acceptance

Start with the common institution-directory handoff. The dominant repeated reason, `member_archive_not_discovered`, occurred in 104 member checkpoint rows across five directory routes. This count is per route observation and does not establish 104 distinct institutions or missing concursos.

1. Sample one retained missed member from each directory route. Classify the break as missing official homepage, archive link missed on the verified portal, unsupported archive format, or no archive evidenced. Inspect successful neighbors as controls.
2. Repair the first shared discovery rule that reproduces across official sites. Require a verified directory-to-portal link and retain the archive URL and evidence. Preserve unverified, blocked, and incomplete outcomes. Keep transport and date-window failures independently visible.
3. Add fixtures for varied labels or link layouts, misleading off-site links and a successful existing route. Replay the five directory roots in isolation and report newly qualified archive routes and unchanged gaps. An archive URL alone cannot satisfy date coverage.
4. Compare the subsequent blind run against the independent expected publications only after discovery completes. Record three denominators separately: expected source routes, expected official acts, and expected catalog entries. For an expected act that misses the catalog, record the first failing stage.

## Existing evidence

- [November 18 blind discovery and catalog verification](blind-pilot-coverage-20261118.md) documents recovered entries and residual source gaps.
- [Frozen-week evaluation](c-blind-week.md) provides the existing oracle and its scope. It does not certify the November 18–19 observations or an older-active backfill.
- The November 20 live observations and checkpoint exports were inspected without modifying the database, services, or other drafts.
