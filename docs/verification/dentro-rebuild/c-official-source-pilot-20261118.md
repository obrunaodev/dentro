# Official-source pilot · November 17–18, 2026

Two live runs used seven frozen official roots and explicit publication dates in an isolated PostgreSQL 16 and CPU candidate. The November 17 run examined a completed publication day. The November 18 run was an early observation of that day and could miss editions published later. Neither run received expected publication IDs or attachment URLs. The ranges below count acquisitions at their respective source stages. Gazette acts, native page leads and institution listing rows are distinct measures.

| Root | November 17 | November 18 |
|---|---|---|
| Diário Oficial da União | Checked, 6 editions and 2,999 listed acts | Checked, 3 editions and 3,715 listed acts |
| Jornal Minas Gerais | Checked, 3 published cadernos and 63 native page leads | Checked, 3 published cadernos and 46 native page leads |
| Diário Oficial de Belo Horizonte | Checked, 1 edition and 126 listed acts | Checked, 1 edition and 89 listed acts |
| Federal legislative | Partial, 4 bulletin PDFs and 5 page leads | Partial, 2 coverage gaps and no PDFs |
| Assembleia Legislativa de Minas Gerais | Checked, 1 gazette PDF and 14 native page leads | Checked, 1 gazette PDF and 10 native page leads |
| Prefeitura de Belo Horizonte | Partial, 6 coverage gaps and no dated recruitment rows | Partial, 6 coverage gaps and no dated recruitment rows |
| Câmara Municipal de Belo Horizonte | Checked, 2 listed acts | Checked, 3 listed acts |

Each observation committed seven checkpoints. Both offline replays committed zero and retained five checked and two partial results apiece. Independent SHA-256 checks verified 85 retained bodies in the November 17 run and 79 in the November 18 run. The isolated migration printed `PASS: iaia migrations applied=99 total=99`. The federal legislative gaps include a Senate journal inventory or unqualified publication channels. Partial municipal executive results retain historical limits, undated attachments and transport failures where observed.

## Publication evidence

- **Federal.** The new Section 3 reader attached three official single-page PDFs to native IDs already discovered in edition 216. The printed masthead and authentication code independently confirmed each locator. The titles appeared once on each corresponding page. Page 203 lists the result of a TRE-MG locality choice for judicial-area analyst positions. Page 200 shows an MPU result correction for Técnico do MPU, Administração/DF. Page 152 extends the validity of the CVM Analista and Inspetor concurso from Edital 1/2024 by 24 months. These are later acts. The page receipts carry no finding of an open registration or an eligible technology role. [TRE-MG PDF](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=17%2F11%2F2026&jornal=530&pagina=203) · [MPU PDF](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=17%2F11%2F2026&jornal=530&pagina=200) · [CVM PDF](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=17%2F11%2F2026&jornal=530&pagina=152)
- **Minas Gerais.** A directed May 26 date check started from the ALMG homepage and found one 25-page gazette PDF through its public OpenAPI archive. Physical page 1 names code 204, Analista de Sistemas, Área de Seleção I, Desenvolvimento de Sistemas. The same decision extends the validity of the listed specialties in Edital 1/2022 by two years from June 4, 2026. The separately reviewed institution event and announcement agree. This establishes a later lifecycle act for a named role. The original opening and its exact authority still need review to associate it in the catalog. [Gazette](https://mediaserver.almg.gov.br/acervo/577/784/2577784.pdf) · [ALMG announcement](https://www.almg.gov.br/comunicacao/noticias/arquivos/Assembleia-prorroga-validade-de-concurso-publico/)
- **Belo Horizonte.** A directed June 13 check from the PBH homepage found the opening of SMED Edital 001/2026. A June 16–17 check found all three dated attachment rows. The original and consolidated PDFs describe permanent municipal teaching positions and print registration from 00:00 on December 21, 2026 through 23:59 on January 19, 2027 Brasília time. The one-page June 17 retificação changes specified items and leaves those original registration clocks in the consolidated text. The original prints publication on June 13 and its employer attachment row is dated June 16. The DOM summaries and individual public act JSON separately confirm original act 484840 on June 13 and amendment act 485045 on June 17. The PDF captions 7518 and 7520 are distinct from the respective current API issue IDs 7697 and 7699. [Employer detail](https://prefeitura.pbh.gov.br/educacao/oportunidades-de-trabalho/concurso-publico-001-2026) · [Original PDF](https://prefeitura.pbh.gov.br/sites/default/files/estrutura-de-governo/educacao/oportunidades-de-trabalho/edital-smed-n-001_20026.pdf) · [Original act](https://api-dom.pbh.gov.br/api/v1/edicoes/atos/484840/publicado) · [Amendment act](https://api-dom.pbh.gov.br/api/v1/edicoes/atos/485045/publicado)

The three new source probes reached verified listing or publication bytes and native PDF text. They have no new D1 origins, typed offering decisions or admissions. The DOU page export is a separate backend operator command. The ALMG and PBH probes use the existing date-range and archive readers plus exact PDF review. A separate control on the same isolated database and SeaweedFS replayed retained TRF6 evidence through the existing reviewed source, D1, D2 and E2 offering. The control printed `Ran 1 test in 10.009s` and `OK`.

## Section 3 bridge

The reader checks the current PostgreSQL receipt before and after acquiring the selected pages. It rehashes and reparses the original Section 3 listing. Its public viewer query uses the observed print-page number and exact date. A fixed regular Section 3 journal code is backed by the existing reviewed DOU endpoint and the printed page authentication code. Unsupported sections, extra editions and incomplete listing or PDF evidence stay unresolved. The export preserves the listing digest, direct HTTP receipt, PDF digest, native text digest and title comparison per selected record. It does not create C2 authority or write to the catalog.

The strongest alternative was downloading every listed DOU page during daily acquisition. The November 17 Section 3 listing included 2,057 acts. Bounded post-listing selection keeps daily inventory independent of attachment-server failures and retains one receipt per selected printed page.

| Retained receipt | SHA-256 |
|---|---|
| `nov17-durable/checkpoints.jsonl` | `2439ec1db5b4d6f0b0e2d844a1af292e7d9360d022b1c75a2e07f0ca18db34dc` |
| `nov18-durable/checkpoints.jsonl` | `16485a2340e0641cbc3eb8e419dcfc5b7a35209855e2b68c4c776f2f8b68263a` |
| `nov17-dou-pages/pages.json` | `24772bec439ba0b12bf601c522c27c71e98d844102b382e167f419d5eafbf691` |
| `almg-independent-act/checkpoints.jsonl` | `692791eaef818faa50d4cd3b9afc1ec2babbf580b1a6341d3c531d6ce18cd05c` |
| `bh-independent-opening/checkpoints.jsonl` | `5ec64b753152470053038e19ccb025ed53c72da8e7b2ad976ef3b7c912562c10` |
| `bh-independent-amendment/checkpoints.jsonl` | `73942917db13f4226011e616dec31b478b8876b7182b782e2c077aae4346e910` |

Receipts and original bodies are sealed under `/private/tmp/dentro-pilot-evidence-20261118`. The DOU page, listing, PostgreSQL checkpoint and handoff tests printed `Ran 30 tests in 2.271s` and `OK`.
