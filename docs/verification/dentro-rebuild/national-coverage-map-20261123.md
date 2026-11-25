# Nationwide source map bootstrap

The November 23, 2026 capture reconciles the current IBGE locality IDs with the existing Dentro source export. It creates one inventory row for each of the 5,571 statistical localities, including 5,569 ordinary municipalities and the two special locality records. It also inventories all 27 federative units and the federal scope.

| Measured item | Count |
| --- | ---: |
| Existing source records retained with a URL and provenance | 3,019 |
| Ordinary municipalities with a legacy Diário candidate | 2,514 |
| Official directory links for municipal institutions | 1,603 |
| Municipalities with one or more official directory links | 1,244 |
| Ordinary municipalities with neither a directory link from these captures nor a legacy Diário candidate | 2,154 |
| Scoped route records exported from the live verified history | 24 |
| Newly verified publishers | 0 |

The new directory links come from three official sources. The Paraná government supplied 546 links across 397 municipalities. ALESP supplied 623 São Paulo prefeitura links. The TCE-PI API supplied 434 Prefeitura and Câmara links across 224 municipalities. Names are matched within the UF and the TCE-PI rows are matched by IBGE code. The map retains the official directory URL and byte digest. Presence in a directory identifies a lead for the institution website. Publisher qualification still requires evidence that a particular Diário publishes for that institution.

The live history export contains 15 Diário and nine órgão route records across 15 scopes. These are existing history observations, with dates and evidence digests. The map retains legacy research candidates separately. Both sets are limited to the authority and scope represented by their original evidence.

The map is a seed inventory. It has no complete count of indirect employers and no nationwide banca directory, and it makes no claim about continuous coverage of archive dates. The municipal gaps are explicit. Ordinary municipalities carry their expected institution families, while Brasília and Fernando de Noronha use the existing special-locality classifications. No production import or scheduling change was made. All source collection and reconciliation for this export used official directory captures, deterministic processing and a read-only export from iaia.

## Reproduce the export

Extract `rebuild/inventory/national-coverage-inputs.tar.gz` into an empty directory and run:

```sh
python3 -B tools/build_national_coverage.py /path/to/captures \
  backend/reference_data/official_sources.json /path/to/national-coverage-map.json.gz
```

Two builds produced byte-identical output. Checks confirmed a unique row per IBGE locality, all 27 UFs, two special locality records, valid source references and SHA-256 fields on all 24 existing verified-route records.

## Shared publisher and organizer expansion

The expanded capture adds the [CIGA Diário entity directory](https://static.dom.sc.gov.br/?r=site%2Fpage&view=entidades). It maps 945 publisher-reported entities to all 295 Santa Catarina localities and preserves the 96 entries in the separate association and consortium sections with their native identifiers. It leaves the 96 entries unassigned to individual municipalities. This proves the publisher reports the relationships. It does not qualify a dated archive reader or establish exclusive legal publication authority. With this evidence included, 1,860 ordinary municipalities still have no mapped lead, down from 2,154 in the first capture.

The [nationwide banca seed list](../../../rebuild/inventory/national-organizer-seeds.json) records 16 distinct organizations. Eleven have exact official contest evidence. The other five are named in the Polícia Federal procurement market study, retained as discovery leads. Contact domains printed in the study carry no automatic website or contest qualification. An organizer assignment remains tied to its individual concurso and stated role scope. The national count of bancas remains unknown, so no completeness percentage is reported.

## Nationwide organizer research pass

The banca inventory now includes **43 organizer identities**. Forty-two have contest-specific public evidence, and IBAM remains a procurement lead. The 50 contest evidence records contain at least one example in every UF and the federal scope. Their geographic labels identify the specific procuring institution or contest, which can differ from an organizer's operating area.

Read the seed through `python3 -B -m rebuild.inventory.organizers`, or pass `--host www.vunesp.com.br` to match an exact organizer hostname. The reader keeps event links separate from general sites and retains access holds. These are research inputs to discovery. They carry no permission to fetch arbitrary URLs, activate a source, or apply a known banca to another concurso. The live crawler has no new automatic import from this artifact.

No national completeness percentage is available. The official records establish nationwide sampling and those individual assignments. Unidentified local organizers, historical name variants, in-house commissions and unobserved contracts remain open. Expansion can reconcile the official PNCP contract corpus with Diários, órgão editais and known banca event pages.

## Organizer discovery integration

The inventory contains 49 organizers with documented contest evidence. This pass added Consulpam, Tupy, FUCAP, Unicampo, Ágata and JCM from contracts or editais and verified the previous IBAM research lead against a signed-contract listing. Twelve organizer URLs are available as site or event leads.

The iaia scout reads the inventory for banca work. It recognizes exact event links and contest links already observed on an official root, and gives the model a name hint when a search result matches an exact inventory hostname. It keeps new organizers discoverable through the existing search. Directly seeding a queue with every organizer URL would sever the link to the contest being investigated. The official edital and referral verifier is still required before the worker records evidence.

Fifteen regressions passed in an isolated container on iaia. A live read from the official São Paulo page found SMGE2304 through the inventory-assisted path and retained a verified official edital digest through the existing 403 fallback. No production service or queue was changed.

## November 24 registry expansion

The retained captures now include the [Senado Interlegis service directory](https://sigi.interlegis.leg.br/api/servicos/), the [SIGPub publisher map](https://www.diariomunicipal.com.br/), the [FAMEM Diário](https://diariooficial.famem.org.br/), and the 2025 and 2024 [PNTP official transparency datasets](https://pntp.atricon.org.br/dados-abertos/). The PNTP workbook projection can be reproduced with `tools/extract_pntp_directory.py`. The 2024 workbook fills institutional scopes missing from newer or previously retained evidence.

- **5,467 of 5,569 ordinary municipalities** have at least one mapped lead. The 102 unrepresented municipalities are in BA (46), RS (24), PB (12), MG (9), CE (6), MA (4) and RN (1).
- SIGPub exposes **2,588 publisher and entity relationships** for 2,255 municipalities. FAMEM contributed named edition evidence for 63 municipalities. The captures preserve the official authority, entity ID or original edition, as applicable.
- PNTP has 267 retained nonmunicipal institutional referrals. The worker can look up mapped federal and state powers by scope. State-owned enterprises and consortia remain directory evidence until their institutional scope is established.
- Isolated live probes qualified the official legislative portals of Grão Mogol and Curral Novo do Piauí, a dated original SIGPub act for Abaeté, and its own named FAMEM gazette witness for the tested Maranhão scope. These samples do not establish nationwide date coverage.

Outside these samples, directory and publisher leads require live qualification. A qualified institutional homepage still needs a usable concurso archive or verified publication path for daily crawling. Municipal indirect bodies, unsupported publishers, and the banca denominator remain open. No production route or running service changed in this pass.

## November 24 archive and directory follow-up

The [Rio Grande do Sul planning department directory](https://iede.rs.gov.br/server/rest/services/SEPLAG/Sedes_Prefeituras_Municipais/MapServer/0) supplied 493 formally usable URL candidates across 497 returned prefeitura records. The 2023 [PNTP workbook](https://pntp.atricon.org.br/dados-abertos/) filled remaining branch gaps after newer inputs. An additional 33 municipal leads retain exact prefeitura titles and response digests from HTTPS government websites. The generated map now has at least one lead for **5,555 of 5,569 municipalities**.

The 14 municipalities without a mapped lead are Ribeirãozinho do Maranhão (MA), Parambu and Senador Sá (CE), Januário Cicco (RN), Gurinhém (PB), Itiúba, Jaguarari, Santa Bárbara, Santa Maria da Vitória, Uibaí and Vereda (BA), and Angelândia, Crisólita and Sobrália (MG). A named result in a search index does not replace verification against the live official response.

The SIGPub qualification reader now checks advertised pagination against the exact publisher, entity and date range. Its bounded scan returns the next page explicitly. An isolated run on iaia read Abaeté's November 1–24 listing in two batches, reached the final page and reported 122 distinct original-act links across five pages. This verifies date-range listing traversal for one entity. It does not demonstrate that every original was fetched, that the daily scheduler consumes this route or that the other publisher and branch scopes are covered.

## Registry-backed SIGPub intake

The municipality inventory now has an institutional or publisher lead for **5,569 of 5,569** ordinary municipalities. This pass added 13 leads with HTTP response digests, including legislative portals for five missing municipalities and explicit identity evidence for the renamed municipalities of Ribeirãozinho do Maranhão and Boa Saúde. The final municipality, Uibaí, is represented by an exact historical gazette witness dated April 30, 2026. Its prefeitura endpoint returned a page for a different entity and the [linked publisher](https://www.ipmbrasil.org.br/DiarioOficial/ba/pmuibai/home) returned HTTP 403 on iaia. The original PDF is readable but the live archive remains held. Branded publisher landing pages with no usable dated archive remain discovery evidence.

Across the nationwide map, 5,445 localities have a directory or supported shared-publisher lead specifically assigned to the municipal Executive, and 5,228 have one assigned to the municipal Legislative. These counts exclude unscoped legacy entries, CIGA entries and the Uibaí historical witness. They measure evidence for lookup and discovery.

The scheduler accepts one exact municipal scope through `python -m rebuild.listings.daily enroll-sigpub --scope SCOPE --due YYYY-MM-DD`. It reads only previously qualified SIGPub routes from PostgreSQL. The date-range reader verifies the returned entity, date and page number, follows same-query pagination, retains the original HTML and extracted text, and flags failed original downloads. An explicit empty listing is distinct from a generic page or a mismatched entity. Registry fallback keeps an inaccessible publisher pending even when an official portal links to it.

On iaia, a live Abaeté sample recorded valid empty results on November 20 and 22. The November 24 scan retained five originals and two concurso-related leads, with one original still held because its download timed out. In isolated PostgreSQL, a scoped fixture ran through enrollment, scheduler claim, original retention and checkpoint export. This release does not enroll routes in production automatically or publish municipal SIGPub results to the stable catalog.

A read-only check of current iaia history found Diário route records in **4 federal, 5 state and 6 municipal scopes**. There were **22 enabled date-range schedules** and none used SIGPub at the time of the check. History counts include routes whose access or breadth may have changed and do not certify all dates or issuers in those scopes.

A live, bounded probe sampled one executive issuer per configured SIGPub search endpoint and then up to three additional issuers for initially held endpoints. **17 of 22 endpoints** yielded a dated listing and readable original for at least one exact scope. The five endpoints still held in this sample were APPM (PI), Sergipe, AMURC (BA), MS and AMM-MT. The first issuer tested on each of those five returned a recognized empty listing for October 25–November 24. An empty response is insufficient to verify the original-document path, and a passing sample applies to the tested issuer.

## Acre archive reader

The reader uses the live [Diário Oficial do Acre](https://diario.ac.gov.br/) home and its public month form, then rechecks the issuer, printed date and edition number in the original PDF. The reviewed root is in `rebuild/listings/acre_sources.json`. It retains archive responses, original PDFs and page text by digest. Dates without a verified issue stay unresolved.

An isolated run on iaia verified editions 14.399 and 14.400 for November 23–24, 2026. It extracted 114 and 192 pages respectively, identified 84 pages for publication screening, and reported no acquisition gaps in that two-day window. Acrelândia appears on PDF page 49 of issue 14.399 and page 97 of issue 14.400. The former contains Portarias 650/2026 and 653/2026. Replaying the two retained originals reproduced both text digests and passed the stricter cover checks. The SIGPub verification container continued independently. No production schedule changed.

## Stable Acre enrollment and parallel publisher work

The stable iaia daily scheduler uses the Acre state Executive root with a one-day lookback. Its first unattended observation (November 24) completed and retained the original 114-page issue 14.399 for November 23, with SHA-256 `a26a8cd4d4f934beeb45902246aa323a2ad4aabe47ab888cda584da83fafdfb9`. PostgreSQL recorded the official route for `state:executive:12:-`. The target advanced to the November 25 scheduler day. Verification of the next new issue after 14.400 remains pending publication and the following daily observation.

The scheduler release was staged as a narrow overlay on the running release, preserving its existing profiles and roots. The first attempt exposed a compatibility gap where the running release sent an already-extracted Acre PDF through its generic edition extractor. A targeted compatibility guard and reclaim of the abandoned Acre lease allowed the unattended job to finish. The deployment comparison showed unchanged IDs and PIDs for other running containers during the scheduler switch.

For the national investigation, the longer bounded SIGPub verification window recovered routes that published nothing in the preceding month. The FAMEM verifier found a current issuer in edition 3984 even when given a seed whose exact PDF was absent from the live index. It requires the same publisher and exact municipality in the replacement edition.

Santa Catarina's [CIGA Diário](https://diariomunicipal.sc.gov.br/) reader follows the issuer-specific public search, verifies pagination, and retains publisher PDFs through reviewed redirects. For entries linking into a signed edition, the reader acquires the edition and extracts the advertised page. A live isolated replay in Jaraguá do Sul on November 24 verified four listing pages and 39 documents with no acquisition gaps in that sample: 27 PDF originals, three official PDF renditions, and nine references into a signed edition. The signed edition contained Portaria 1763/2026 at PDF page 697. CIGA enrollment is implemented and tested against isolated PostgreSQL. Its live verification batches remain separate from the stable catalog.

On iaia, the batch receipts and original bodies are stored under `/home/iaia/dentro-national-registry.sU6GUv/national-run`. The state reachability scan tried 30 legacy URLs and observed 14 HTTP 200 responses, three HTTP 404 responses and 13 transport/reader holds. This is endpoint triage. Coverage still requires dated listings and confirmed original acts. The Acre next-edition receipt watcher is read-only and writes under `/home/iaia/dentro-acre-daily.bfEB6k`.

The stable scheduler also enrolled the [Roraima official month archive](https://imprensaoficial.rr.gov.br/_inicial/). Its November 24 unattended observation retained 122-page edition 5.291 for November 23. The original digest `efd864b05e1ad632c5b6bd48f2d65d2d8a05378b1a14edb6114db26fcff67406` matched the evidence file, and the registry recorded `state:executive:14:-`. The public month form is limited to the reviewed endpoint and the issue referenced in the dated listing.

The updated live scope discovery worker loaded the nationwide map. An initial bounded wave queued two route checks per UF plus two checks for the known CIGA sample in Jaraguá do Sul. The original SIGPub process completed all 2,588 scope and entity combinations and started a bounded retry of held routes. CIGA completed 561 checks and the follow-up ended with 521 verified and 40 held. Those batch receipts are evidence for exact scope verification. They do not independently enroll daily schedules or establish complete nationwide coverage.

## Stable CIGA and SIGPub acquisition

The shared-reader deployment overlaid only the stable scheduler components required by CIGA and SIGPub. It preserved Acre, Roraima and the other configured readers. The first wave enrolled two CIGA and four SIGPub scopes from exact verified PostgreSQL routes. A further wave enrolled one CIGA and three SIGPub scopes after both readers had retained original acts automatically. The first completed CIGA scope, Abdon Batista, retained three originals. The first four SIGPub scopes retained 17 originals, including 12 publication leads, across Alta Floresta D'Oeste, Alvarães, Amajari and Abaetetuba. Each retained original matched the recorded SHA-256. These are acquisition checkpoints. Catalog admission is separate.

The final isolated verification pass checked 2,588 SIGPub routes, with 1,883 verified and 705 held. CIGA verified 521 of 561 checked routes. The full isolated batches were not enrolled en masse. Stable scheduling uses scopes already proven in PostgreSQL and adds bounded waves.

On November 24, Acre's official index still advertised 14.400 as the latest issue. Its next stable observation remains scheduled for November 25 to read the previous publication day, and the read-only watcher still has no proof of an issue beyond 14.400.

A separate [Tocantins](https://diariooficial.to.gov.br/) reader recovered dated search results and revalidated original issues 7.186 and 7.187 for November 19 and 23 on iaia. It retained 169 pages across the two editions without acquisition gaps. The updated portal verifier also independently recovered Água Doce do Norte's official órgão page after disregarding a duplicated cosmetic layout ID. These two changes were verified in isolation.

A second snapshot after the rollout found ten enrolled routes, seven completed observations and three awaiting their first run. The completed CIGA observations retained 21 originals and one screening lead. The completed SIGPub observations retained 60 originals and 28 screening leads. A two-hour feeder enrolls up to two new CIGA and four new SIGPub routes per wave once at most two stable scheduler jobs are due. The enrollment helper uses recent exact registry records and skips existing schedules.

## Tocantins rollout and held publisher recovery

The stable scheduler enrolled the Tocantins Executive archive and completed its November 24 observation without a manual crawl. It retained the 68-page edition 7.187 for November 23, verified the PDF SHA-256 and registered the source for `state:executive:17:-`. The two scheduler switches in this pass preserved container IDs and PIDs for unrelated running services.

The latest pre-repair audit covered 27 SIGPub schedules and four CIGA schedules. Historical receipts showed one incomplete day for each reader. SIGPub held Acaraú's 1,396,372-byte article because the generic DOM element ceiling rejected its large annex table. The revised reader retained the full original plus 704,022 bytes of extracted text on isolated replay. CIGA held Jaraguá do Sul because the signed issue 5.299 was 50,972,039 bytes and the search exceeded five pages. The revised reader reuses the same retained signed issue for multiple acts, allows a larger download only along the exact publisher storage edge, and remains bounded by source-specific page, request, byte and time limits. The isolated replay finished seven pages and 64 originals with no gaps. Both fixes were deployed to the stable scheduler.

Acre's official home still advertised edition 14.400 on November 24. Its next observation remains due November 25. The watcher had no receipt for a newer edition at the time of the audit.

The deployed readers also completed exact-date repair runs against the live scheduler database and evidence store. Acaraú retained three originals and Jaraguá do Sul retained 64, both with zero gaps. The repair runs appended immutable verified checkpoints and kept the earlier incomplete observations for audit. All recovered original hashes matched their retained files.

## November 24 held-route recovery

AMM-MT's [official publication archive](https://amm.diariomunicipal.org/publicacoes/) offered a second route for 136 Mato Grosso scopes whose SIGPub queries had no verified dated act. Its live roster binds each Prefeitura or Câmara to its publisher ID. The reader checks the selected issuer, date and continuation in the listing, then matches the issuer and edition date on the original. The isolated verification recovered 127 scopes and held nine without a readable dated original.

The CIGA qualification retry used longer dated windows and followed exact signed-edition references. It recovered 21 of the 40 held routes. The other 19 still lack a scope-matched dated original. The live registry also supplied an independently verified FGM route for Acreúna, Goiás, previously held on the AGM route. These recoveries leave 577 of the original 705 SIGPub holds and 19 CIGA holds open.

The deployed source discovery worker recorded the 148 AMM-MT and CIGA routes in the stable PostgreSQL registry. Import verified 314 distinct retained evidence hashes. Four routes were enrolled for a first live check on November 24. Another 144 were scheduled in batches of 12, with 48 first checks on each of November 25, 26 and 27. Acreúna was enrolled separately using its verified FGM route. Both worker deployments preserved container IDs and PIDs for unrelated services. The publisher tests passed 43 cases on the isolated setup and 11 compatibility cases against the staged scheduler release.

Acre's official home still advertised edition 14.400 on November 24. Its next scheduled observation is November 25 at 00:00 São Paulo time. The watcher had no evidence of a later edition.

The unattended first wave completed Bandeirante (13 originals), Iraceminha (three) and Acorizal (two). All 18 retained originals matched the hashes in their checkpoints. The observations recorded zero acquisition gaps and nine screening leads. This verifies scheduled acquisition and evidence retention. Catalog publication was outside this check. Replaying the 148-route enrollment added zero schedules.

## ASSOMASUL and municipal alternatives

The first scheduled November 24 wave finished all five routes. The AMM-MT, CIGA and FGM checkpoints retained 33 originals with verified hashes and zero acquisition gaps. The three subsequent 48-route waves are scheduled for November 25–27. At the November 24 check, none was due yet.

The [ASSOMASUL archive](https://diariooficialms.com.br/assomasul) uses a dated public request that returns the edition and supplement links. The reader checks each edition's printed date and number. An issuer binding requires the exact Prefeitura or Câmara name in both the edition's contents and the original page indicated there. Twelve original editions or supplements dated November 11–24 yielded 36 verified scope matches among 56 previously held MS routes. All 36 were recorded in PostgreSQL. One shared daily schedule fetches the edition once for all municipalities. Its first unattended completion retained issue 4224 for November 23 with 36 named issuer pages, zero acquisition gaps and matching PDF SHA-256. This is evidence intake. The reader currently retains the shared original and issuer page references without submitting those acts to the contest catalog.

Three CIGA-held executive scopes now have local archive evidence in the registry. Itajaí issue 3360 contains Portaria 5215/2026 on page 15. Criciúma issue 4109 contains Decreto SG 1677/26 on page 2. Joinville issue 3095 links directly to Decreto 74580, SEI document 31704507. Their official archive and original bodies were retained and hash-verified. Daily readers for these three local archives still need qualification. Sixteen other CIGA scopes and 541 SIGPub scopes still lack a verified alternative from this pass.

The [Acre Diário](https://diario.ac.gov.br/) still advertised issue 14.400 on November 24. The watcher contained no later receipt. The November 25 observation is due at 00:00 São Paulo time.

The scheduler-only deployment preserved the IDs and PIDs of all other running containers. The final isolated regression suite ran 15 tests.

## November 25 municipal readers and signed ASSOMASUL intake

The live originals qualified on iaia for November 24: Itajaí issue 3361 (61 pages), Criciúma issue 4109 (61 pages) and Joinville issue 3096 (147 pages). All three isolated runs and first unattended production checks had zero acquisition gaps. The production originals matched their retained PDF hashes. The daily reader resolves each issue from the current publisher listing and checks its printed number and date. Itajaí uses dated rows with direct PDFs. Criciúma uses its linked edition page. Joinville uses the official complete-edition PDF linked by the archive controller. Fetching individual Joinville act URLs would require hundreds of requests for one issue. The scheduler-only rollout preserved unrelated container IDs and PIDs. Eight isolated compatibility and regression tests passed.

ASSOMASUL issue 4225 was acquired automatically in the November 25 scheduler run. A separate historical replay reviewed Selvíria's [original opening](https://sgim.com.br/selviria/uploads/concursos/20240502101436-G8CW.pdf), [final homologação](https://www.sgim.com.br/selviria/uploads/concursos/20241127113837-UB21.pdf) and [issue 4219](https://diario-oficial-prd.nyc3.digitaloceanspaces.com/files/media/156337/4219---13-11-2026.pdf) page 447. The 13th summons cites Concurso 01/2024 and is marked sub judice. Reviewed signed intake produced one finalized contest, `b906fe24-41fc-430c-82e5-c90e29226581`. The receiver acknowledged sequences 559–561, and the catalog database contains the notice once in the latest revision. A separate committed replay returned the same sequence and created no revision. The public pilot excludes Selvíria by geography. Unattended discovery-to-admission for ASSOMASUL remains open.

The November 25 publisher wave finished 38 of 48 routes cleanly. All ten incomplete routes were AMM-MT originals with an unverified issuer or edition date. All eight CIGA routes in that wave completed. The November 26 and 27 waves each have 48 scheduled routes.

Acre's November 25 worker observation retained edition 14.400 from November 24. The official site now advertises edition 14.401 for November 25, and iaia downloaded the 10,655,585-byte original and verified its printed masthead. The automatic observation for that publication day is due November 26.

## Nationwide registry and scheduler audit, November 25

The read-only audit joined every applicable inventory scope to the current registry, discovery demand, enabled schedules and latest observation receipts under one PostgreSQL snapshot. It excluded two historical Belo Horizonte rows for inapplicable municipal powers. The denominator contains 5,569 municipal executive scopes, 5,569 municipal legislative scopes, and 27 scopes per state-level power, including DF. The four federal powers each have one scope. A scope can contain multiple institutions or publisher channels, so counts measure the presence of coverage at the stated level.

| Level | Applicable scopes | Scopes with Diário records | Scopes with órgão records | Scopes with enabled associated schedule | Latest observed check with evidence |
| --- | ---: | ---: | ---: | ---: | ---: |
| Federal | 4 | 4 | 1 | 4 | 4 |
| State/DF | 108 | 8 | 5 | 7 | 2 |
| Municipal | 11,138 | 2,587 | 73 | 271 | 139 |
| Total | 11,250 | 2,599 | 79 | 282 | 145 |

Municipal Diário records break down into 2,126 executive and 461 legislative scopes. State Diário records cover five executive scopes and one each in legislative, judiciary and independent institutions. Shared schedules count only when their URL matches a registered Diário route. A completed shared run is an associated checkpoint, and may omit an individual issuer on a given day. Two scopes have banca records. Banca relationships are concurso-specific and do not have a meaningful fixed scope denominator.

An evidence import registered 1,823 SIGPub and 515 CIGA routes from prior isolated runs. It matched each candidate to the inventoried scope, revalidated SIGPub's exact issuer and dated result cards, and verified 5,271 retained response hashes across the inputs. Embedded roster references are inventory provenance and their digest was matched to the stored inventory route when available. An additional 55 routes had already been registered. The import establishes source qualification; unattended scheduling is separately measured. Three small waves add four SIGPub and four CIGA checks per day on November 26–28.

Among the earlier held-route cohort, 554 entries still have no registered Diário for their exact scope. The largest groups are AMM-MG (156), FEMURN (78), FAMEP (47), FAMURS (31), APPM (30), APRECE (26) and CIGA (16). This scope-based count can differ from the number of exact legacy route rows that still need replacement or daily verification.

The [DOEMPI archive](https://sggp.com.br/doem) confirmed São João do Piauí against its live issuer roster. Isolated verification retained November 24 edition 462 and November 25 editions 463 and 464. The stable scheduler acquired edition 462 unattended, with 18 pages, a matching PDF hash and zero gaps. This closes one held APPM route through an operational alternative. The DOPP archive exposed dated issue 1357, with six held municipal names in its contents. That edition was about 90 MiB, and a contents match alone does not qualify an issuer route. AMM-MT sample failures were traced to acts rendered as SVG-only publication pages. They require verified extraction before those gaps can close.

Acre's November 25 checkpoint retained issue 14.400 from November 24. The daily check for issue 14.401 is due November 26. The registry import added no service restarts. The DOEMPI rollout recreated only the scheduler, with other container IDs and PIDs unchanged. Nine reader compatibility and regression tests passed.

The row-level audit, verification inputs, and importer receipts were retained on iaia under `/home/iaia/dentro-national-evidence-import.mcoamY`.

## November 25 AMM-MG holds

All 156 held entries were included in the official-root pass. The inventory supplied official institution roots for 126. The navigation probe read an archive for 43 scopes. Two recurring source families supplied 22 candidates for original-document verification. Six exact issuer and date matches passed and entered the live PostgreSQL registry. The other 150 holds remain open; an archive link alone does not qualify them. The shared AMM-MG issue 4406 for November 23 had no exact issuer-heading match for the held cohort in the sampled text. Its public calendar can return both regular and extra issues, so the single-issue sample does not settle shared-publisher coverage.

| Municipality | Verified issue | Original publication day | First scheduler day |
| --- | --- | --- | --- |
| Barbacena | 670 | 2026-11-24 | 2026-11-25 |
| Central de Minas | 220 | 2026-10-29 | 2026-11-26 |
| Engenheiro Caldas | 110 | 2026-11-25 | 2026-11-26 |
| Onça de Pitangui | 216 | 2026-11-23 | 2026-11-26 |
| Novo Cruzeiro | 431 | 2026-11-19 | 2026-11-26 |
| Taiobeiras | 895 | 2026-11-25 | 2026-11-26 |

Profiles derive the scoped URL and publisher checks from official institution evidence. The archive reader matches date and edition from the dated row or publisher viewer, then verifies the exact municipality, government branch and date in the original PDF. For county-named publisher storage, it accepts only the scoped tenant. Guessing download URLs would bypass the publisher's dated listing and was rejected.

Barbacena's first unattended run retained all 12 pages, matched the SHA-256 and recorded zero gaps. The other five routes have enabled schedules and await their first receipts. The existing November 25 AMM-MT/CIGA wave remains 38 complete and ten incomplete. November 26 and 27 publisher waves were still pending. On iaia, the detailed root sweep and originals are in `/home/iaia/dentro-amm-mg-holds.Dn7ghP/out`.

Acre 14.401 matched its original PDF masthead and SHA-256 `cfc383fbbf124130b75dd9037c8bbb8ec6032a653db87e4f6e8899e406cf3973`. It was still November 25 when checked. The next unattended observation is due November 26, and the watcher has no receipt for 14.401 yet.

Twelve reader tests passed. The deployment commands recreated only the scheduler. The backup container separately changed PID during the second deployment comparison, retained its container ID and was running when checked. No action was taken on it.

## November 25 shared-calendar follow-up

The AMM-MG public calendar was queried for both regular and extra editions on all 15 dates from November 11 through 25. The probe retained ten regular and five extra original PDFs after matching their printed date and publisher. The other 15 calendar responses returned the publisher's generic error without an edition link, so they provide no proof of absence. None of the 15 verified issues contained a matching exact issuer heading for the 150 held scopes. The calendar pass is not evidence of historical absence.

The municipal alternative pass qualified Montezuma and Rio Doce using the PDF links advertised inside each official dated edition card. Both routes verified November 24 and 25 originals. The reader takes the number, date and PDF link from the same card, then matches the issuer, branch, date and edition number in the original. We used these card bindings because matching a download by its filename alone loses the edition context. Both verified routes were registered and enrolled as a bounded pair. This leaves 148 of the 150 holds open. A current original HTML act was also found for Senador Modestino Gonçalves, whose dated HTML archive still needs a qualified reader.

The five older Minas enrollments are still due November 26. The November 25 publisher wave remains 38 complete and ten incomplete. The official Acre site still lists 14.401, and its scheduled observation remains due November 26. At this check the watcher had no later receipt. Only the crawler scheduler was recreated during the rollout, and the IDs and PIDs of unrelated containers matched. Thirteen tests passed.

Both November 25 unattended checks completed. Montezuma retained the one-page issue 1194, and Rio Doce retained the nine-page issue 1457. Both issues were published November 24. The retained originals matched their recorded hashes and both checkpoints had zero gaps. Calendar and municipal evidence remain under `/home/iaia/dentro-amm-mg-holds.Dn7ghP/out`.

## Senador Modestino Gonçalves HTML reader

The 148 held scopes were compared against the prior official-root sweep. It contained 118 institution roots and 35 scopes with a readable archive. One matched this HTML article format, Senador Modestino Gonçalves. The reader is configured from the verified archive URL and municipality and branch. It binds the date from each article card to its original URL and checks the original's structured publisher and publication date against the visible title, date and issuer. The reader follows only the archive's next advertised page when the target day extends to the listing boundary. Merely accepting a date in an article URL would allow a mismatched original, so qualification requires agreement with the publication card and original.

The official November 24 text for act 509 qualified in an isolated live check and was recorded in PostgreSQL. It is a processo seletivo simplificado and serves as archive acquisition evidence. Catalog admission was not exercised for this act. This deployment covered one compatible route and leaves 147 AMM-MG holds open. The other archive formats remain separate.

The November 26 daily receipts for Central de Minas, Engenheiro Caldas, Onça de Pitangui, Novo Cruzeiro and Taiobeiras remained pending on November 25. Montezuma and Rio Doce retain their completed November 25 observations. Acre still advertises 14.401 for November 25. The worker is due November 26 and the watcher had no receipt for 14.401. Sixteen tests passed. The deployment recreated only the crawler scheduler and left unrelated container IDs and PIDs unchanged.

The live November 25 unattended observation completed with one retained original HTML act from November 24 and zero gaps. Both the original and extracted text matched the hashes recorded in the checkpoint.
