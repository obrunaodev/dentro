# Official source coverage recheck on iaia · 2026-11-17

The final November 2–8 rerun independently verified all 21 main gazette source-days. The crawler started from the original 14 official roots in a bounded CPU-only container against isolated PostgreSQL 16. The previous run, historical benchmark, and their hashes were preserved. The new run used date ranges and source policies as inputs. The crawler had no benchmark answer inputs. The evaluator ran outside its mounts.

## Gazette and archive results

| Source | Fresh result | Remaining gap |
|---|---|---|
| DOU | 7 of 7 source-days independently verified, including 15,432 acts. November 6 Section 3 yielded 2,503 acts. | The final November 2 checkpoint needed one retry. |
| Jornal Minas Gerais | 7 of 7 source-days independently verified. | |
| Diário Oficial de Belo Horizonte | 7 of 7 source-days independently verified, including 389 stable acts. | |
| Federal executive directory | 40 official directory entries retained. | Individual members' publication archives remain unqualified. |
| Câmara dos Deputados | 7 calendar dates and 8 verified Boletim Administrativo PDFs, including supplements. | Senado and other federal legislative archive channels are outside this inventory. |
| CNJ court directory | 6 official federal regional court profiles retained. | Member publication archives and other court families remain unqualified. |
| Minas Gerais executive directory | 96 official organizational entries retained. | Individual members' publication archives remain unqualified. |
| Assembleia Legislativa de Minas Gerais | 5 Diário do Legislativo PDFs verified, including the erratum. | The gazette index and linked files were verified for this window. |
| TJMG | The official monthly administrative and edital calendars each listed editions dated November 3–6. | The signed PDF route requires CAPTCHA. Calendar dates are edition dates. |
| Belo Horizonte executive directory | 48 official organizational entries retained. | Individual members' publication archives remain unqualified. |
| Câmara Municipal de Belo Horizonte | 1 dated appointment lead retained. | The Câmara caption names Portaria 23.633/2026. Its linked DOM act 493764 is titled Portarias 23.631/2026 and 23.632/2026. No new publication identity was accepted from the caption. |
| Accounts court directory | 34 directory entries retained. The TCE-MG calendar covered all 7 dates and yielded 4 verified DOC PDFs. | The other listed accounts courts still need their own archive qualifications. |

The nine institutional roots all yielded evidence. One reached `checked` for the configured window and eight remain `partial` for the reasons above. Native PDF screening produced 74 page leads from the 17 institutional PDFs. A page lead is a location for follow-up within a document. Concurso identity and eligibility are downstream decisions. The run stopped at acquisition and verification.

Queries and pagination follow the official protocols. Reviewed navigation starts with the publisher's own links. A complete directory block establishes membership evidence only. The separate archive checkpoint records exact dates, empty listings, missing bodies, and disputed links. [Câmara bulletin and supplement calendar](https://www.camara.leg.br/boletim-administrativo/) · [ALMG gazette](https://www.almg.gov.br/transparencia/diario-do-legislativo/index.html) · [TJMG Diário sources](https://www.tjmg.jus.br/portal-tjmg/diarios-de-justica-eletronicos-djen/) · [TCE-MG edition calendar](https://doc.tce.mg.gov.br/) · [CMBH appointment listing](https://www.cmbh.mg.gov.br/transparencia/concursos/2023/nomeacoes)

## DOU failure and evidence

Before the rerun a direct iaia probe got HTTP 200 for the canonical November 6 Section 3 URL. It took 26.341873 seconds to receive the first byte and 26.866391 seconds total. The transport probe discarded the body. The first full rerun proved 14 of 21 main gazette source-days after all seven federal dates hit timeouts or HTTP 502 during publisher navigation. The earlier sealed run preserves its 20 of 21 source-days and 1,095 verified November 6 DOU acts from other sections and extras.

The official publisher homepage embeds a navigation iframe. The crawler now follows that verified route when standard navigation fails and gives a slow Section 3 request one immediate 45-second retry within the existing source-day limit. A global timeout increase would consume the shared source-day budget on requests that already finish under the normal limit. The targeted recheck reached the reader through that iframe and retained three exact-date Section 3 responses. One official article path contained consecutive internal slashes. Its exact URL returned HTTP 200 and the previous parser rejected the full section because of it. The corrected parser preserves that path while enforcing the publisher host, safe path segments, exact date, section, and numeric ID. Independent offline replay and the final live acquisition each verified 2,503 Section 3 acts and 3,598 acts across seven editions for the day, with zero gaps. [Imprensa Nacional](https://www.gov.br/imprensanacional/pt-br) · [Exact publisher article](https://www.in.gov.br/web/dou/-/aviso-de-inexigibilidade-de-licitacao-n-70//2026-742335064)

TCE-MG's DOC endpoint omitted its intermediate certificate. Its supplement is available only to the isolated crawler for `doc.tce.mg.gov.br`, matches SHA-256 `6542d176bed50f193c0ce297ae44ecd8a0a86bec2ede682769344059b4e78530` and chains to the normal system root with hostname verification. [Sectigo certificate chain reference](https://support.sectigo.com/Com_KnowledgeDetailPage?Id=kA0Uj0000005KHR)

| Evidence on iaia | SHA-256 |
|---|---|
| `unseen/checkpoints.jsonl` from the original run | `74ad09baac95b8fd9a7d5b7cb30460627b7114008b547d736b9e4416b3dc0e2c` |
| `unseen/coverage-remediation/first-pass.jsonl` | `58012f54fc5a07ef32b10647a1a34ccf287388372a1d43b66b3f3d1ffc8c011c` |
| `unseen/coverage-remediation/checkpoints.jsonl` after the federal-only retry | `ee24185e5e64ce2eae31ae5b48faa6d102a10253c432983d3c0cc2583f7a8f9c` |
| `unseen/coverage-remediation/dou-discovery/checkpoints.jsonl` with retained HTTP 200 Section 3 responses | `ab03ddadf8754c7f421177cf7e6d50ca0283fda9984b39d8f6d43f81f16191b2` |
| `unseen/coverage-remediation/final-week/first-pass.jsonl` | `2011476a063798299717156a3b433897cfc9998841586202dae106ce9e9f99e3` |
| `unseen/coverage-remediation/final-week/checkpoints.jsonl` after the successful November 2 DOU retry | `34f55d18644e96960fee27985d04b10a447c03c9bd901de6a788a81d0c73ec63` |

The candidate suite reported `Ran 58 tests in 0.074s` and `OK` with PostgreSQL 16. The independent evaluator suite reported `Ran 28 tests in 0.045s` and `OK`. The offline PostgreSQL replay reported `new_checkpoints: 0` and preserved the final export hash. The evaluator rehashed 151 retained evidence bodies. Eight of nine tracked running container states, start times and restart counters matched. The pre-existing Dentro database-backup container's restart counter increased from 2,354 to 2,380 during the work. The isolated workers were the only crawler containers touched. Run evidence and the PostgreSQL checkpoints stay on iaia under `/home/iaia/dentro-date-range.R4Z6StTr`.
