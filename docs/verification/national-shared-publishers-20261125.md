# Nationwide Diário registry and catalog delivery

Production snapshot on 2026-11-25. A scope pairs a jurisdiction with a government power or independent-institution category. The inventory contains 11,250 such scopes. The browser reads a new export from iaia every 15 minutes. [Live coverage](http://localhost:18129/?cobertura=1)

## Verified progress

| Status | 19:45 BRT | 20:20 BRT |
| --- | ---: | ---: |
| Recent completed check | 946 | 1,537 |
| Scheduled, awaiting current evidence | 1,764 | 2,274 |
| Verified route, awaiting scheduling | 13 | 18 |
| No registered Diário route | 8,527 | 7,421 |

| State | New scopes from the publisher work | Missing before | Missing at snapshot |
| --- | ---: | ---: | ---: |
| SP | 595 | 1,291 | 696 |
| MG | 392 | 1,250 | 858 |
| BA | 102 | 838 | 735 |

The three publisher investigations added **1,089** formerly missing scope routes. The total fell by 1,106 across Brazil while the existing discovery workers continued. A recent check requires a completed dated archive observation. It can establish an empty publication day. A shared edition can establish several powers when the original shows evidence for each one. These counts measure Diário coverage. Measuring concurso recall requires independently enumerated acts.

## From source to unattended check

- **São Paulo**. A 90-day search of the official Caderno Municípios identified 595 new scopes in 526 municipalities. The nightly discovery job examines a three-day overlap for newly seen issuers. Identified issuers have individual daily checks. An unattended Campos do Jordão check retained the official summary, original JSON and public article URL. The November 24 convocação remains held because it lacks evidence identifying its original opening. [Official act](https://www.doe.sp.gov.br/municipios/campos-do-jordao/edital-de-convocacao-n-04-2026-20261123311112142302419) · [SP receipts](sp-doe-municipal-20261125.md)
- **Minas Gerais**. The AMM reader added four new scopes. The separate Jornal Minas Gerais municipal section added 388 after checking 27 original sections across 45 dates. Its regular job registers newly seen cities and powers when a printed act proves each identity. For November 24, the official section contained 97 verified scopes, including both powers in Alfenas. The printed records on page 1 were 2283196 and 2283323. The AMM daily receipt independently attested 208 scopes. Some scopes use both publishers. [Jornal Minas Gerais original](https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorId/331358) · [Minas Gerais receipts](dentro-rebuild/mg-shared-publication-20261125.md)
- **Bahia**. Official issuer referrals and dated PDF mastheads established 102 daily routes in 97 municipalities. Abaré and Santa Inês had completed unattended runs. The historical scan retained 232 editions and flagged 998 pages for concurso screening. No individual contest linkage was verified in that batch. The normal discovery worker now qualifies new IMAP tenants under the same exact issuer and edition rules. [Abaré issue 6703](https://diof.io.org.br/api/diario-oficial/download/2026_11_246703000031) · [Bahia receipts](bahia-imap-20261125.md)

## Signed delivery and replay

The DOM/ES reader started from the official statewide root and the registered Câmara de Aracruz scope. Its November 1–24 date run completed all 24 checks with zero pending retries. An edition index omitted its page field. The reader recovered the location from that act’s official metadata and checked it against the edition page count. Missing evidence on both sources still holds the act. [Official gazette](https://ioes.dio.es.gov.br/dom)

The stable receiver acknowledged the opening of November 6 and the direct corrections published November 16 and 24 as sequences 564, 565 and 566. Inspection of the database serving localhost found three distinct acts on revision 3 of contest 33e2ef4b-9ea2-4484-881a-c2686e394a93. Replay reused sequence 566. After hardening the correction rule against negation, suspension and conflicting contest references, all three production acts passed revalidation. The separate November 18 correction to a previous publication remains held. Aracruz is outside the anonymous homepage’s pilot locations. [Câmara concurso archive](https://www.aracruz.es.leg.br/transparencia/concurso-publico-1) · [Preview scope](http://localhost:18129/api/catalog/access)

A follow-up retained 18 Bahia location/power leads for the DOEM publisher and three dated originals. Those cases need a daily reader that handles the tenant archive, pagination and image-only issuer covers. They have no coverage credit yet. [Bahia lead inventory and originals](bahia-imap-20261125.md)

## Discovery worker and browser

Municipal homepages can declare their text encoding in a transport header or in HTML. The discovery worker used to lose the transport declaration. The deployed fix recovered the Câmara de Tiradentes from its official directory, validated its ISO-8859-1 homepage, and registered the órgão once across two submissions. Prefeitura de Pontal declares conflicting encodings and stays pending. This change verifies institutional identity. Identifying its Diário is a separate check. [Câmara de Tiradentes](https://www.camaratiradentes.mg.gov.br/)

The public browser rendered 11,250 distinct scopes and the four figures in the table. São Paulo issuer discovery runs daily at 06:47 on iaia using `tools.seed_sp_doe_publishers --days 3 --seconds 120 --missing-only --register`. Each new verified issuer can be enrolled by the existing staggered scheduler.

## Release evidence

The combined candidate suites used disposable PostgreSQL 16 databases. Daily readers and coverage export reported `Ran 49 tests in 1.148s`, `OK`. Signed intake reported `Ran 27 tests in 0.521s`, `OK`. Bahia discovery and routing reported `Ran 19 tests in 0.707s`, `OK`. The final discovery candidate with strict charset handling reported `Ran 21 tests in 0.679s`, `OK`. The 49 other running containers kept their IDs across the regional rollouts. Stable release was limited to Dentro’s source discovery, daily reader and signed-intake worker. Each role has its own compose rollback command in the iaia release directory.

Credit for a whole publisher membership would have produced a higher coverage number. A membership cannot show which power published on a date. The implemented check requires the issuer on the retained original, or a completed date lookup bound to that exact issuer.
