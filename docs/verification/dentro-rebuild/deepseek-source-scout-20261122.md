# DeepSeek V4.1 Flash source-route benchmark — November 22, 2026

OpenCode Go served `opencode-go/deepseek-v4.1-flash` for 20 cases sampled from unresolved pilot receipts. The cases contained the public authority, official starting root, failed URL and failure reason. The model completed one search per case. The single Prodemge setup check is outside the denominator.

**9 of 20 confirmed (45%)**, 4 unconfirmed proposals, and 7 without a candidate. A recovery required a distinct official alternate that could be fetched from iaia and evidence of a real concurso act for the same institution. Where a proposed index omitted an act URL, its own links were checked. Act headers were inspected from the retained PDFs.

| Authority | Outcome | Evidence or blocker |
|---|---|---|
| TRT da 10ª Região | No candidate | Search did not yield a supported alternate. |
| TRT da 3ª Região | Verified alternate | Edital 01/2022, abertura [Proposed route](https://portal.trt3.jus.br/internet/transparencia/pessoal-1/concursos/servidor-1/concurso-2022/editais) |
| Câmara dos Deputados | Verified alternate | Edital 1, Analista Legislativo, October 2, 2026 [Proposed route](https://www2.camara.leg.br/transparencia/recursos-humanos/concursos) |
| TRF da 2ª Região | Verified alternate | Edital 78/2026, magistracy exam summons [Proposed route](https://www.trf2.jus.br/trf2/consultas-e-servicos/concursos-publicos-para-magistrados) |
| TRF da 5ª Região | Verified alternate | Edital 17/2024, staff opening [Proposed route](https://www.trf5.jus.br/index.php/servidores-e-nomeacoes) |
| TRF da 4ª Região | Verified alternate | Edital 20/2026, staff concurso notice [Proposed route](https://www.trf4.jus.br/concurso) |
| TRF da 6ª Região | No candidate | Search did not yield a supported alternate. |
| TRF da 1ª Região | Verified alternate | Edital 1, June 12, 2024, staff opening [Proposed route](https://trf1.jus.br/trf1/concursos/8-concurso-publico-para-o-trf-1-regiao-2024) |
| TRF da 3ª Região | Held | TLS connection timed out to the proposed TRF3 routes. [Proposed route](https://www.trf3.jus.br/sege/concurso-servidores/2026/editais) |
| Fundação João Pinheiro | Held | TLS certificate chain validation failed. [Proposed route](https://fjp.mg.gov.br/editais-de-concursos-e-processos-seletivos) |
| SES-MG | No candidate | Search did not yield a supported alternate. |
| Prodemge | No candidate | Search did not yield a supported alternate. |
| Fhemig | Held | Official server returned an unsupported content encoding in the current reader. [Proposed route](https://www.fhemig.mg.gov.br/como-ingressar-na-fhemig/concurso-publico-2023) |
| Hemominas | Verified alternate | Edital 01/2024, permanent staff [Proposed route](https://hemominas.mg.gov.br/concurso-publico) |
| IPSEMG | No candidate | Search did not yield a supported alternate. |
| Hospital Municipal Odilon Behrens | No candidate | Search did not yield a supported alternate. |
| Secretaria Municipal de Educação de Belo Horizonte | Verified alternate | Edital SMED 03/2023, education staff opening [Proposed route](https://prefeitura.pbh.gov.br/educacao/oportunidades-de-trabalho/concurso-publico-003-2023) |
| Belotur | No candidate | Search did not yield a supported alternate. |
| URBEL Belo Horizonte | Held | Already-known generic DOM landing page returned a JavaScript shell. No URBEL act was fetched. [Proposed route](https://dom-web.pbh.gov.br/) |
| Prodabel | Verified alternate | Edital 01/2024, final registration decision [Proposed route](https://prefeitura.pbh.gov.br/prodabel/oportunidades-de-trabalho/concurso-publico-1-2024) |

The verified alternate counts were 6 Federal, 1 Minas Gerais, and 2 Belo Horizonte. The exact proposed URLs for the nine verified alternatives were absent from the live registry history. That is an exact-URL comparison. Some events and acts were already known, and no full date-window or signed catalog delivery was tested here.

All 20 model runs completed, with a median elapsed time of 14.0 seconds. The CLI returned zero in its model cost field. OpenCode reports hosted search billing separately, so actual spend must be checked in Console. No registry entries were written and no running service was restarted. Qwen remained on iaia. [OpenCode web-search billing](https://opencode.ai/docs/console/websearch/)
