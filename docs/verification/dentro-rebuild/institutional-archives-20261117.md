# Institutional archive verification · November 2–8, 2026

The isolated iaia PostgreSQL candidate ran the week again from the original 14 official roots. The independent evaluator verified all 21 main gazette source-days, 15,432 DOU acts, 389 municipal DOM acts, and 198 retained source bodies in the full-week export. The TCU recovery and the member observations have separate receipts. None of these checks publishes a catalog item.

## Official archive results

| Previously open root | Verified evidence for the window | Remaining qualification |
|---|---|---|
| Federal legislative | Seven exact date checks in each administrative bulletin archive. Eight Câmara PDFs and eight Senado BASF PDFs. | Other legislative channels, including DSF and DCN, have separate archives. The observed November 5 full issues for those two journals exceed the 48 MiB response limit. |
| MG judiciary | Both TJMG DJe calendars list editions dated November 3–6. Four official Administrativo HTML consultations were verified. | Signed PDFs require CAPTCHA. The Editais caderno has no equivalent in the verified HTML reader. The court distinguishes consultation content and legally certified publications. |
| BH legislative | Seven exact DOM date checks, four issues, and 20 issuer- and body-confirmed Câmara acts. The scoped archive passed. | The Câmara's caption for one linked appointment disagrees with the DOM number. Dentro records the correction alongside the unmodified source links. |
| Accounts courts | Seven TCE-MG DOC dates, four PDFs. A separate iaia recheck verified seven TCU bulletin dates and eight PDFs, after one longer official-route retry. | Other member routes retain their own availability and date-window results. |
| Federal executive | 40 listed members attempted, 14 linked archive routes found. | A verified date index is still needed for the individual archive searches. |
| CNJ federal regional court directory | All six listed profiles attempted. Three verified portals reached. | Individual member archive dates remain unqualified. Other court families are outside the directory's reviewed scope. |
| Minas Gerais executive | 96 roster entries attempted, 12 linked archive routes found. | Individual archive date windows and blocked routes remain explicit. |
| Belo Horizonte executive | 48 roster entries attempted, one member archive route found. A separate official PBH archive recheck found no opening edital in the dated Concurso Público or Seleção Pública lists. It checked 15 contest histories and one formal selection history for later attachments. | Seven of 1,851 attachment rows have no publication date. Municipal company archives, PSS and older records outside the retained website listing have separate coverage. |

The CMBH appointments page labels its link as Portaria 23.633. The linked November 6 DOM record contains Portaria 23.632, the appointment for Concurso Público 01/2023. Portaria 23.633 was signed November 6 and published November 7, and assigns vereadores to committees. The standard association checks all numbered sections, exact issuer, edition, and text. The publisher's 20 Câmara acts are already included in the main municipal DOM count. [Câmara appointment listing](https://www.cmbh.mg.gov.br/transparencia/concursos/2023/nomeacoes) · [Portaria 23.632](https://dom-web.pbh.gov.br/visualizacao/ato/493764) · [Portaria 23.633](https://dom-web.pbh.gov.br/visualizacao/ato/493867)

[Senado BASF](https://www.senado.leg.br/transparencia/gestgov/basf.asp) · [DSF and DCN](https://legis.senado.leg.br/diarios/ver) · [TCU bulletin archive](https://portal.tcu.gov.br/btcu) · [TJMG signed archive and HTML consultation](https://www.tjmg.jus.br/portal-tjmg/diarios-de-justica-eletronicos-djen/) · [PBH recruitment archive](https://prefeitura.pbh.gov.br/oportunidades-de-trabalho)

## Member census and replay

The loader rebuilt each member plan from the retained directory body and durable PostgreSQL receipt. A different parser independently reconstructed all five memberships and verified the completed observations. Of 224 entries, 35 reached an official archive route, 115 reached an official portal without a verified archive route, and 74 remained blocked. No member-specific dated edital link was independently verified by the generic reader during the week. These are roster entries, which can include internal units and councils as well as hiring institutions.

One retry recovered two temporarily blocked portals. The largest remaining blocked categories were missing or ambiguous official homepage links (20), unverified origin or redirect changes (15), and TLS certificate failures (11). The crawler keeps these per-member gaps. The host-specific supplements for ARSAE, TCE-AP and TCE-PE each validated the leaf hostname and chain to the existing trust store before use. They applied only to the isolated crawler. [Sectigo intermediate certificates](https://support.sectigo.com/Com_KnowledgeDetailPage?Id=kA0Uj0000005KHR) · [DigiCert intermediate certificates](https://knowledge.digicert.com/general-information/digicert-trusted-root-authority-certificates)

Astra 6.2 reviewed the archive design. A directory row, a linked archive page, a complete edition index, and an exact official act carry different claims. Matching arbitrary links from the official homepage would be simpler, but would allow one member's publication to be assigned to another member on the same shared portal. The bound member scopes and independent HTML parser reject that substitution.

The exports, original observations and independent results are under `/home/iaia/dentro-date-range.R4Z6StTr/unseen/institutional-archives` on iaia. `result-sha256.txt` seals the full week, five rosters, both member slices, and the TCU and PBH rechecks. The earlier sealed week and historical pilot remain available. All nine original running containers were checked. The only recorded state change was the pre-existing Dentro backup job's recurring restart count, from 2,387 to 2,410. This verification launched isolated CPU workers and never operated on that backup service.

Crawler regressions in the pinned PostgreSQL candidate returned `Ran 80 tests in 0.124s` and `OK`. The independent evaluator suite returned `Ran 55 tests in 0.244s` and `OK`. The earlier sealed final-week export and all six new evidence exports passed `sha256sum -c`.
