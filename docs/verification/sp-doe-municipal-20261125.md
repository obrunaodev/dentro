# São Paulo municipal Diário discovery

A blind run on iaia read every date from October 26 through November 24, 2026, using the official Caderno Municípios date query and IBGE municipality names. The 30 date queries returned 4,880 acts. For 519 scopes across 472 municipalities, the public original confirmed the date, municipality, issuer ID and exact executive or legislative label. Each scope has a content-addressed copy of its original and dated listing. One original request timed out and a second act for that issuer qualified. There were 409 acts without an exact direct issuer match. [Official Diário summary](https://www.doe.sp.gov.br/sumario)

| Diário registry on iaia | Before | After |
| --- | ---: | ---: |
| Executive municipal scopes with new source evidence | 0 | 462 |
| Legislative municipal scopes with new source evidence | 0 | 57 |
| All SP scopes with Diário history | 3 | 522 |
| SP scopes with Diário still to identify | 1,291 | 772 |

The replay verified every original against its dated listing and added zero new scopes on the second registration. There are 518 new daily schedules staggered over six hours beginning November 26. Câmara de Campos do Jordão was reserved for a first check after the reader deployment. Manual checks of the enrolled profiles returned `checked` for Monteiro Lobato on October 26 (two originals) and Câmara de Santana de Parnaíba on November 18 (one original). These manual checks did not change schedule results.

Original screening found 22 recruitment mentions, including follow-ups and procurement for hiring an organizer. Two official opening notices announced five concursos. The first names Instituto Aplicativa for Monteiro Lobato 01/2026. The second announces Jandira PJAN2601–PJAN2604 and links to the municipal concurso portal and Vunesp. The blind run linked zero signed editais to the catalog. [Monteiro Lobato notice](https://www.doe.sp.gov.br/municipios/monteiro-lobato/edital-de-abertura-concurso-publico-n-01-2026-20261023313601222229976) [Jandira notice](https://www.doe.sp.gov.br/municipios/jandira/aviso-de-concurso-publico-2026110631289182264198)

Using the municipal headings from the printed edition was considered. The public original supplies the issuer power directly and keeps each act independently replayable. The state chapter carries acts sent to Prodesp. Dedicated municipal archives and subordinate issuers have separate coverage.

Run `python -Bm tools.seed_sp_doe_publishers --end 2026-11-24 --days 30 --evidence <body-directory> --output <receipt.json.gz>` to repeat the scan. Iaia retained the receipt and source bodies under `/home/iaia/dentro-discovery-3983b95.DxHjqo/evidence/sp-doe-20261125`. The focused suite reported `Ran 5 tests in 0.008s` and `OK` in the source-recheck runtime.
