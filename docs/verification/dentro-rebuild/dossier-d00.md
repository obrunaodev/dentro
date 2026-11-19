# D00 · Official dossier baseline

Observed on November 18, 2026 at 22:37 São Paulo time. The stable preview publishes verified acts for both frozen concursos. The source database has no dossier queue or document, page and origin tables from the dossier candidate. The independent manifests below are the comparison evidence for the pilot.

## Frozen cases and holdout

| Case | Stable canonical contest | Gazette identity | Exact organizer identity |
| --- | --- | --- | --- |
| Federal · CGU, Auditor Federal de Finanças e Controle | `ecab1be6-4e77-47ee-b415-adb2e423ce93` | Portaria MGI 5.093 of June 22, published June 24, DOU `714435116`. Edital CGU 1 signed October 8, published October 9, DOU `737675154`, Section 3 p. 155. | Cebraspe event `CGU_26_AFFC`, public event ID `3392`. |
| Municipal · Hospital Metropolitano Odilon Behrens (HOB) | `819e09a4-89d7-4db9-b69b-3ccbcddddd81` | Edital 01/2026 of July 7, DOM act `486117`, issue API ID `7713`, HOB órgão API ID `2294`. Retificação 01 is DOM act `489154`, issue API ID `7750`. | IBGP event `708`, exact employer and edital title in the official ongoing index and event payload. |

The prospective holdout is the publication week **November 23–29, 2026 inclusive**, São Paulo time, across Federal, Minas Gerais and Belo Horizonte. The baseline source files and fingerprints below pin the official roots for this cohort. After closure, an independent reviewer enumerates openings, related procedural acts and organizer referrals directly in the official publishers. Preserve publisher IDs, source URLs, observed event manifests and retrieval gaps as the answer key. The blind runner receives roots and dates. Score gazette acts discovered, canonical contests linked and remaining coverage gaps separately, before applying career preferences. No act list has been observed for that future window.


The 18-root baseline is `rebuild/listings/pilot_sources.json` (SHA-256 `7def1ada035d928ba56540800bf412100740920483e19f69aad737b8c20e714f`) and `rebuild/listings/range_sources.json` (SHA-256 `9bc9e3d32c797f595d1ffa2546ca304dfd0e47f690b0a44144dc3e87c9b69fac`). Reserve separate counts for the 21 core publisher-days and institutional archive checks. Seal acquisition receipts before comparison, retain retry receipts, and record legally published, first available and observed dates independently. An inaccessible or unqualified archive contributes a coverage gap. An empty day requires publisher evidence.

For D01, use CGU as the existing-approval replay case and HOB as the verified act-only case. Both must converge on the frozen live contest IDs within the isolated release verification.

## Current database and processes

The source authority was identified by the running workers' Docker network, and the receiver by the preview API network. Both PostgreSQL queries ran inside `BEGIN READ ONLY` followed by `ROLLBACK`.

| Observation | Query result |
| --- | --- |
| iaia migration max and count | `127\|127` |
| iaia dossier queue relation | Empty result value from `to_regclass('public.dentro_iaia_contest_dossier')` |
| Range schedules | `range\|t\|18`, `range\|f\|4` |
| Full-edital intake | `captured\|4`, `existing\|1`, `held\|26`, `queued\|4` |
| General public evidence | `origin\|145`, `bodies\|102`, `native_runs\|129`, `native_candidates\|156` |
| iaia ordered transfer stream, allocated and acknowledged | `iaia-events\|78\|78` |
| Preview app migration max and count | `25\|25` |
| Preview receiver stream, cursor and blocked-through | `iaia-events\|78\|0` |
| Preview official lifecycle revisions and distinct identities | `40\|34` |

The source DB is `dentro-rebuild-b11-autopreview-live-iaia-db-1` (`dentro_iaia`). The preview receiver DB is `dentro-rebuild-b11-deploy380f9ca-vps-db-1` (`dentro_vps`). The general evidence totals cover the existing public collection. A scoped query of public origins by the sampled gazette, organizer and HOB edital URLs returned zero rows. The lifecycle snapshot proofs described below are separately recorded evidence.

The running stable CPU services were source recheck (`rebuild.listings.daily`, 60s), DOU intake (`daily_qualification`, 15s), full-edital capture (`daily_edition`, 30s), official acts (`act_intake`, 30s), daily opening (`daily_opening`, 60s), references and reconciliation (`daily_updates`, 60s each) and signed delivery (15s). The earlier daily official worker runs on its own database network. No dossier process appeared in the running container inventory. Source migrations 0128–0132 and the standalone dossier worker are present in candidate commit `9ef6ba8`.

The live HTTP health response was `{"status":"ready","database":"postgresql"}`. The default lifecycle query returned 32 rows, all specialties returned 34 and historical references returned 6. Each query used `limit=100` and returned `next_cursor: null`.

## Federal trace

1. The live DOU opening HTML supplies the same Cebraspe event in its printed referrals. The employer archive links the original DOU act and independently designates that organizer. The physical Section 3 p. 155 fetched directly with SHA-256 `820df3f3b45f7766984049b7fe8cfb5411a17af2f68063c4a11f769cbd8459ec`. [June authorization](https://www.in.gov.br/web/dou/-/portaria-mgi-n-5.093-de-22-de-junho-de-2026-714435116) · [October opening](https://www.in.gov.br/web/dou/-/edital-cgu-n-1-de-8-de-outubro-de-2026-737675154) · [Employer archive](https://www.gov.br/cgu/pt-br/acesso-a-informacao/concursos/concursos-publicos/) · [Organizer event](https://www.cebraspe.org.br/concursos/cgu_26_affc)
2. In iaia, authorization act `17552c640645c87275ebf85f500b2c3c0640b9a9f6a85ff119551a039f51b4a0` and opening act `b10e5930472a0cf870e97e15f3164b7afea5bed73507f070b188880f82c8c67c` point to the same stable contest. Full-edital intake candidate `af230e95c2ea58eed460a5b91f0e8b69e7c78797b91ba3bf83c5d22cfe5bf7f7` is `existing` with `verified_legacy_edition_recovery`. Its intake receipt digest is `5170b08749844a4a07645561f454285edea9b7af0de77eb1c9dd1e060f82787b`. The opening snapshot has proof `8ffc2e3994aa17ca112db1d5815302a812b547cd885a63ae8bac682445b9ee99`. The running legacy proof binds the printed page and corroborating artifact. [Legacy recovery evidence](authority-archive-pilot-20261118.md)
3. Source act outbox sequences `20` and `21` have acknowledgments. Their message IDs `76b73908-eb76-47ab-8d56-291ed8fb4854` and `fc80014e-8c35-4f1d-8459-e79b377fb86c` match the receiver's lifecycle revisions 1 and 2 for that contest. A fresh catalog read returned the opening and authorization, closed registration and an eligible IT match. Offering `01cc5fd7-8b6c-4d45-b716-f04d5bb18f5c` resolves directly under the same contest and cites DOU p. 155. The earlier stable Chromium receipt records the same IDs. [Live direct offering](http://127.0.0.1:18129/api/catalog/references/01cc5fd7-8b6c-4d45-b716-f04d5bb18f5c) · [Browser verification](authority-archive-pilot-20261118.md#stable-browser-and-signed-delivery)
4. The visible lifecycle ends with the opening and authorization. The organizer's separate amendment and consolidated document inventory is absent from the catalog. Candidate `9ef6ba8` queues full-edital publications at their publication transaction and checks the intake manifest when finishing. This legacy `existing` row needs historical enrollment, and verified act-only entries need their own enrollment path.

### Independent CGU inventory

Follow the opening's event slug and compare it with the employer referral. The Cebraspe landing page serves a JavaScript shell to a static request. Fetch the public event JSON and enumerate both file arrays. The fresh response matched the earlier captured SHA-256 `d3a95ac4a931828fa81625b9a156a4b1d3ac521d28be8b15e895811c988c7256`, with **10** `arquivosEdital` rows and **0** `arquivosGabarito` rows. The CSV-shaped list below records filenames and public posted dates to freeze the exact revisions. The CDN origin is `https://cdn.cebraspe.org.br/concursos/CGU_26_AFFC/arquivos/`. [Official event manifest](https://apis.cebraspe.org.br/cebraspe/eventos/cgu_26_affc)

| Document | Listed date | PDF filename | HTML filename |
| --- | --- | --- | --- |
| Original Edital 1 | October 9 | `C7A60D15CB0DDDFA92233056D728C555505D6B935D7048646D49445EB346F825.pdf` | `90B861E07F72AFB1ECB1B3AE8974443779FFF17388907D1F7F5FDB621761295F.html` |
| Consolidated Edital 1 | October 9 | `9F208573B5EE30224B402D22562A44BD2F387D5E7FBD78CA8A15212F1DE98E7D.pdf` | `77C7C15E437A506F234DFFF162E3FEF494E6ABC4D999EF713D352036F5AB53CF.html` |
| Pix interruption notice | October 9 | `A26FBD902F8715F8D919268DB45102EEEED3469F579C9648BE65D97AE4CAE800.pdf` | `69D6728EE9B06887FB122744A06DCE462200FFE98B37E0E180EBB255ABEC4CD9.html` |
| Edital 2, changes item 6.2.4 and the schedule | October 15 | `8CC969EF9F81DD9088CC93655FE2734C95419BE8A9285A887D96D915605D867C.pdf` | `B876E5E57A0B3D9DDF62ED42FED8D2D2D98737A108723D8353C9191ABA31DAE5.html` |
| Edital 3, changes item 13.14 | November 6 | `73234D1D0E80CD1BBF1DCDDF568C6DE78C7CE7E6FDD42386520B685E49290810.pdf` | `80164BD8886F323773DE1F79AD554307DC02A06A6F97011F2E9897AB45FF8744.html` |

The consolidated PDF identifies its November 6 amendment even though the event lists an October date. October 9 is the listing timestamp for that row. The fetched original was a 69-page PDF (SHA-256 `d4ccc50d4fdff5345ce197658eb60ba0afa85bc841d9aef1b265900c71653985`), and the October 15 amendment was a one-page PDF (SHA-256 `60b757ea292e19ba1bdbb7da06f9deed6d2c6d7db5abc607342b49ab7b98da77`). These are acquisition controls. All ten entries remain pending dossier enrollment, acquisition accounting and unit coverage. [Consolidated PDF](https://cdn.cebraspe.org.br/concursos/CGU_26_AFFC/arquivos/9F208573B5EE30224B402D22562A44BD2F387D5E7FBD78CA8A15212F1DE98E7D.pdf)

## Municipal trace and independent HOB inventory

The municipal act API verified the complete opening title and issuer, and PBH's employer page linked the opening and first amendment by exact act ID. The employer PDF fetched with 52 pages and SHA-256 `0bda0a0c02e07bf30e7dcdc054650e1129dfa42f7d47b1815a5a312c2e81dcd4`, matching both the stable source anchor and lifecycle snapshot. The `bh-active-recruitment` November 16 anchor stores the opening PDF and DOM URL under act key `10fe7974c6371c13d03d731cde1476b3225f9140d75d656b70fb517bb7aaaeae`. No full-edital intake row matched this act ID or the exact employer URL. Source act outbox sequence `10` was acknowledged, and message `64394698-c64d-4248-8325-f23550aa5c30` matches the receiver's lifecycle revision 1. The HTTP catalog returned opening 1/2026 under the frozen contest ID with career pending and no offering ID. [PBH employer detail](https://prefeitura.pbh.gov.br/hospital-metropolitano-odilon-behrens/oportunidades-de-trabalho/concurso-publico-01-2026) · [DOM opening JSON](https://api-dom.pbh.gov.br/api/v1/edicoes/atos/486117/publicado) · [DOM first amendment JSON](https://api-dom.pbh.gov.br/api/v1/edicoes/atos/489154/publicado)

- **Employer HTML.** Read the attachment table in the raw HTML, SHA-256 `e7f5fff3b9e8f7fdd3331cbde5e159f56b78ffcaa662de897bf5924b59ff281c`. It lists nine PDFs dated July 7 (the opening, preliminary schedule and annexes I–VII). The opening row also links DOM act 486117. The separate August 25 row links DOM act 489154. The publisher API response digests are `2c228b824ba954a8142efb4d703e2dc341e601f67f3faea6d79b1f1e6f968017` and `68d875e010ae81bfa3b2271a5cf492d628a907f61934c365835ec85db8e0d313`. [Employer attachment table](https://prefeitura.pbh.gov.br/hospital-metropolitano-odilon-behrens/oportunidades-de-trabalho/concurso-publico-01-2026)
- **Organizer event.** The edital names IBGP. The official ongoing index matched the exact title and supplied event 708 with registration closed. The public event HTML calls the organizer's script to fill seven attachment tabs. Read every tab request identified by this script. The download path is assembled from the event ID, row ID and the API's `nomeReal`. The organizer also displays jobs and cities as structured listings. These were outside the attachment count. [IBGP ongoing index](https://novo.ibgpconcursos.com.br/rest/concurso/emAndamento) · [Event](https://novo.ibgpconcursos.com.br/concurso.jsp?cod=708) · [Public event script](https://novo.ibgpconcursos.com.br/js/concurso2.js?v=3)

| Organizer attachment tab | Exact listed IDs | SHA-256 of returned JSON |
| --- | --- | --- |
| [Editais](https://novo.ibgpconcursos.com.br/rest/concurso/editais/708) | 10: 23142 (consolidated through amendment 1), 23143 (Annex I as amended by amendment 2), 23144–23149 (Annexes II–VII, including amended Annex VII), 23975 and 24459 (amendments 1 and 2). | `e17262ace1ffd171c2e527a0b599c1a7cc7f956e3c28ac8ba45ee8421257814d` |
| [Resultados](https://novo.ibgpconcursos.com.br/rest/concurso/resultados/708) | 12: 24276 and 24396 (fee exemption), 24797–24801 (preliminary applications), 24918–24922 (applications after appeals). | `f2fa24b718a76db5085cc988b68a1e5a7c45fdbeb7746a3ae790eb9bc9b49df7` |
| [Comunicados](https://novo.ibgpconcursos.com.br/rest/concurso/comunicados/708) | 1: 23976 (preliminary schedule). | `0e1e9406c6395931f19477ee52aecc20962c935f2877ae341e87b5badc15076f` |
| [Títulos](https://novo.ibgpconcursos.com.br/rest/concurso/titulos/708), [gabarito](https://novo.ibgpconcursos.com.br/rest/concurso/gabarito/708), [avisos](https://novo.ibgpconcursos.com.br/rest/concurso/avisos/708), [prova](https://novo.ibgpconcursos.com.br/rest/concurso/prova/708) | 0 each. All four returned `[]`. | `4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945` |

The two organizers published revisions under listing dates also used for earlier documents. For HOB, the July 7 listing includes an Annex I explicitly revised by the October 3 amendment. The stable catalog currently shows the original opening and the status observation. The second amendment was identified in the organizer manifest. Its separate DOM identity is pending. The 23 organizer rows and nine employer PDF rows are listed origins, with unique bodies, version relationships and per-unit coverage pending. The test retrieved selected non-result documents. Individual result PDFs were inventoried from the public index with document IDs only.

## Acceptance boundary

D00 traces the live authority and delivery path through the current catalog and independently enumerates the scoped attachment inventories. Dossier enrollment, organizer attachment retention, page indexing, effective fact updates and serving citations from those attachments require the subsequent cards. The two selected cases exercise different current ingress paths. A federal full-edital-only sample would be easier to trace, but excluding HOB would leave the act-only enrollment gap unmeasured. The future holdout has a frozen protocol and no outcome yet.
