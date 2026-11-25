# São Paulo municipal Diário discovery

A blind run on iaia read every date from October 26 through November 24, 2026, using the official Caderno Municípios date query and IBGE municipality names. The 30 date queries returned 4,880 acts. For 519 scopes across 472 municipalities, the public original confirmed the date, municipality, issuer ID and exact executive or legislative label. One original request timed out and a second act for that issuer qualified. [Official Diário summary](https://www.doe.sp.gov.br/sumario)

Two earlier windows located additional publishers for powers still missing. The September 26–October 25 window listed 4,608 acts and verified 50 new scopes. The August 27–September 25 window listed 5,008 acts and verified 26 new scopes. All 90 date queries completed. There were 1,195 acts without an exact direct issuer match. Together the scans verified 595 municipal powers in 526 municipalities with a retained original and dated listing for each.

| Diário registry on iaia | Before | After |
| --- | ---: | ---: |
| Executive municipal scopes with new source evidence | 0 | 516 |
| Legislative municipal scopes with new source evidence | 0 | 79 |
| All SP scopes with Diário history | 3 | 598 |
| SP scopes with Diário still to identify | 1,291 | 696 |

The replay verified every original from the first window against its dated listing and added zero new scopes on the second registration. All 595 qualified scopes have a daily schedule. Their first checks use November 25 for 17 schedules and November 26 for the other 578. Manual checks of the enrolled profiles returned `checked` for Monteiro Lobato on October 26 (two originals) and Câmara de Santana de Parnaíba on November 18 (one original).

The deployed check for Câmara de Campos do Jordão completed on November 25 with one original from November 24, no gaps and no retries. It retained the JSON media type for the summary and document. The staged signed-intake reader replayed the original and preserved its public article URL. The qualification held the act because it lacked an original concurso opening heading. The focused source and signed-intake tests reported `Ran 8 tests in 0.104s` and `OK`. [Published Campos do Jordão act](https://www.doe.sp.gov.br/municipios/campos-do-jordao/edital-de-convocacao-n-04-2026-20261123311112142302419)

Original screening found 24 recruitment mentions, including follow-ups and procurement for hiring an organizer. Two official opening notices announced five concursos. The first names Instituto Aplicativa for Monteiro Lobato 01/2026. The second announces Jandira PJAN2601–PJAN2604 and links to the municipal concurso portal and Vunesp. The blind run linked zero signed editais to the catalog. [Monteiro Lobato notice](https://www.doe.sp.gov.br/municipios/monteiro-lobato/edital-de-abertura-concurso-publico-n-01-2026-20261023313601222229976) [Jandira notice](https://www.doe.sp.gov.br/municipios/jandira/aviso-de-concurso-publico-2026110631289182264198)

Using the municipal headings from the printed edition was considered. The public original supplies the issuer power directly and keeps each act independently replayable. The state chapter carries acts sent to Prodesp. Dedicated municipal archives and subordinate issuers have separate coverage.

Run `python -Bm tools.seed_sp_doe_publishers --end 2026-11-24 --days 30 --evidence <body-directory> --output <receipt.json.gz>` to repeat the first scan. Use `--missing-only` with the registry connection to skip originals from already known scopes. Iaia retained the three dated receipts and source bodies under `/home/iaia/dentro-discovery-3983b95.DxHjqo/evidence/sp-doe-20261125`.
