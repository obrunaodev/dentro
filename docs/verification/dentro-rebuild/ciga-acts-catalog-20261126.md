# CIGA publication and catalog reconciliation

On November 26, 2026, iaia completed the November 9–22 backfill for the 255 enrolled Santa Catarina municipal legislative directories. The starting inventory contained 1,099 distinct publication IDs. The previous run had read 28. This run recovered and archived the publisher’s full individual document for all 1,071 remaining IDs.

| Check | Result |
| --- | --- |
| Official directory dates | 589 issuer-days with publications and 2,981 verified empty issuer-days |
| Source verification | 1,099 listing IDs matched to CIGA’s own full document, including 10 in the Florianópolis edition |
| Archived representations | 1,099 individual publisher XHTML documents and texts, with 1,085 distinct XHTML hashes |
| Intake | 75 records selected for concurso verification after reading all full texts |
| Formal publications | 16 source IDs representing one opening, two retificações and 11 subsequent editais |
| Public catalog | All 14 distinct formal documents appeared once on their independently identified concursos across the current and historical catalog |
| Broader timeline | All 27 distinct acts with a directly verified parent appeared once. Two other notices were withheld |

The 14 documents belong to nine concursos. Águas Frias 01/2026 has the opening and first retificação. Capinzal 01/2026 has the registrations, candidates-per-vacancy table and exam rooms. Guatambu 01/2024, Imbituba 01/2025, Itapema 001/2023 and Monte Castelo 01/2024 each have one convocation. Ituporanga 004/2026 has its second retificação. São Joaquim 01/2026 has the appeal decision and final result. Balneário Rincão 01/2026 has convocations 06 and 07.

One withheld act creates a standing committee without identifying a particular concurso. The other appoints an escriturário in Balneário Rincão without citing the opening. Earlier official notices connect that appointment to 01/2023 through the role and appointee. The crawler kept it off the 01/2026 timeline. Automatic linking through that older appointment evidence remains unverified. [November appointment](https://diariomunicipal.sc.gov.br/atos/8910860) · [Prior official notice](https://diariomunicipal.sc.gov.br/atos/8895321)

The count of 14 measures legal documents. For example, São Joaquim published the same appeal decision twice under different Diário IDs. Both source receipts survive and the candidate sees one timeline entry. Ituporanga’s November 10 retificação belongs to Edital 004/2026. Its text reopens registrations and annuls the exam for a specific role. Santa Terezinha do Progresso’s separately signed decree expressly suspends all stages of its own Edital 001/2026. [Ituporanga retificação](https://diariomunicipal.sc.gov.br/atos/8904038) · [Santa Terezinha decree](https://diariomunicipal.sc.gov.br/atos/8924968)

### How to verify the numbers

1. Start with the frozen issuer listings. Compare each printed publication ID, issuer and date with the Diário’s dated structured export. The 39 official ZIPs total 83,758,953 bytes. Where the publisher supplied multiple structured versions, the independent comparison found zero conflicting texts. [Official CIGA package](https://dados.ciga.sc.gov.br/api/3/action/package_show?id=domsc-publicacoes-de-11-2026)
2. Look up a publication ID in the [compressed per-act hash index](evidence/ciga-acts-archive-20261126.tsv.gz). Its row gives the exact listing, archive resource, source record, XHTML and text SHA-256. iaia stores the individual XHTML and text as content-addressed files. Supplementary PDF, Word or ZIP downloads are separate representations with their own coverage.
3. Open the [catalog reconciliation receipt](evidence/ciga-acts-catalog-20261126.json). Each qualifying document lists the officially verified parent, source IDs, catalog identity and observed match count. The independent check read the whole cohort, including the documents that the production candidate filter excluded. It did not pass known act IDs into discovery.
4. Replay the published cohort and its supporting historical openings. All 589 positive dates replayed with the same 1,099 text hashes. Signed intake replayed 46 delivered source records, including both Águas Frias publications as PDF and XHTML. The outbox remained at 372 rows, sequence 643. The catalog also remained at 79 unique concurso IDs across its two sections. [Stable catalog](http://localhost:18129/)
5. Download all 14 documents through Dentro. All 14 returned HTTP 200 with the expected SHA-256. The two Águas Frias originals are PDFs. The other 12 are original publisher XHTML documents. All 14 report indexed text. A Chromium run with the Santa Catarina publisher unreachable rendered Capinzal’s 10,261-character notice from Dentro. This also checks a fix for phase editais that used to appear on the timeline but returned 404 in the reader.

The reader’s eight archive regressions and 51 intake regressions passed on isolated PostgreSQL 16. The projection suite passed 42 tests. Daily intake runs the verified code at `44e112f6`. The browser and archive services received `ec219930`. Service checks covered the intake worker, the archive peer, its browser API and network relay, and the dossier worker. The Qwen model and the other GPU workloads kept running.

Replaying a real receipt inside the deployed container found that its first release overlay still contained an older `range_ciga.py`. The normal date-window path requires that module’s `verified_rows` function. After including the reviewed module, the corrected release reproduced all 46 decisions in read-only mode before and after the switch. Both the previous release directory and the scoped rollback command remain on iaia.

### Current status versus document delivery

The independent review checked official evidence for 13 parent concursos. Seven have a verified whole-concurso homologação while the catalog still labels them `Edital publicado`. They are Guatambu 01/2024, Itapema 001/2023, Monte Castelo 01/2024, São Joaquim 01/2025 and 01/2026, Urussanga 01/2023, and Balneário Rincão 01/2026. An eighth, Imbituba 01/2025, has a president-signed final classification. Each finding has its opening, official source, dates and explanation in the receipt. Ituporanga’s partial homologação leaves one role outstanding. The Santa Terezinha decree correctly changed its contest to `Suspenso`.

Two already-delivered acts illustrate the status problem. São Joaquim’s Portaria 58/2026 expressly homologates its 2026 concurso. Balneário Rincão’s homologação lists both roles in the opening annex. Both acts are present on the correct timelines. The signed-catalog rules currently protect an admitted document’s identity and lifecycle classification, including the initial neutral classification. Repairing that interpretation requires preserving the original evidence and old signed revision. Republishing the same document as another timeline entry would defeat the duplicate check. [São Joaquim portaria](https://diariomunicipal.sc.gov.br/atos/8907388) · [Balneário Rincão homologação](https://diariomunicipal.sc.gov.br/atos/8924077)
