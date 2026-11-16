# C2.2 · Shared Belo Horizonte municipal publisher

**Status:** two institutional relationships and official act-record reader proofs are imported into isolated iaia PostgreSQL. The source record identifies issuer, act, act date, publication date and edition; page-level issue reader qualification remains open.

## Publisher and authority

The reviewed policy is [`municipal_policy.json`](../../../rebuild/publishers/municipal_policy.json). It names the Diário Oficial do Município de Belo Horizonte (DOM) as one shared publisher and separates publisher identity from each issuer's institutional authority and act scope. Two official API bodies are retained under `evidence/c22-shared-municipal-publisher/`.

The Prefeitura's official [government structure directory](https://prefeitura.pbh.gov.br/estrutura-de-governo) anchors the municipal executive. The official [Câmara institutional page](https://www.cmbh.mg.gov.br/A-C%C3%A2mara/entenda-a-camara) directly links the DOM host. C1.2's institutional seed preserves the Câmara's identity as a distinct legislative body. A1.2c's answer key independently records the DOM host/API, issue summaries, checked executive act bodies, and a set of DOM act IDs attributed to CMBH. Together these support the shared-host relationship for observed executive and legislative acts; they do not prove that every municipal institution must or does publish there.

## Observed scope and limits

The answer key reviewed seven visible DOM edition summaries from 9 through 15 November 2026 and screened native text in their seven complete edition PDFs (238 native-text pages). For this card, the official act API returned record 494237 attributed to SMFA, edition 7807 published 13 November 2026, and record 493974 attributed to CMBH, edition 7803 published 10 November 2026. The responses identify the two bodies separately and include record title, issuer, publication body HTML, issue ID and SHA-256 of the publication body. The source responses are retained byte for byte, SHA-256 addressed by the test, and contain each act's exact issuer-specific content. This proves two issue-record observations, not exact PDF pages. The policy's observed bounds are 10 through 13 November because those are the actual qualified records.

The executive act 494237 is titled “CONCURSO PÚBLICO - EDITAL SMFA Nº 05/2023 - PRORROGAÇÃO DO PRAZO DE VALIDADE”; its body says the Secretary of Municipal Finance extends the validity of the Agente Fazendário contest for two years, with act date 12 November 2026. The Câmara act 493974 is “AVISO DE LICITAÇÃO - PREGÃO ELETRÔNICO Nº 35/2026”; its body explicitly says the Câmara Municipal de Belo Horizonte publishes the notice, with act date 9 November 2026. The DOM API metadata further identifies executive power for SMFA and legislative power for CMBH. The CMBH seed is an independent official institutional record. No C1.3 directory-membership receipt for that Câmara record is retained; this policy records the seed identity and does not claim a directory-membership link.

## Exact reader proof gap

The exact API act bodies bind issuer, act title, dates and issue IDs for both institutions. However, the API's `edicoes/{id}` route returned HTTP 401 and a download URL derived from the act's internal minio document hash returned HTTP 404. Thus no official whole issue or page bytes and no page number/digest were obtained for these two acts. The exact reader medium established is the official published act record, not a page-level PDF reader qualification. No continuous period or date range beyond these two observations is qualified.

## Isolated database receipt

Migration 0018 adds a separate table for DOM exact act-record observations. It retains the immutable API response bytes, validates DOM's declared HTML body hash, links each row to the seeded institution, records each issuer's act scope and explicit C1 directory-anchor status, and sets `reader_medium=official_act_record`. This path does not change C2.1's exact PDF page qualification rules.

The isolated candidate `review20261116b` applied migration 0018 (`PASS: iaia migrations applied=1 total=18`); the repeat returned `PASS: iaia migrations applied=0 total=18`. The new two-test municipal policy suite returned `Ran 2 tests ... OK`. Import replay returned the same observation IDs twice: `50f13afefff2616b93835aeed36d550ed404860133ba16695ba1a7daf5e87576` (SMFA) and `a9b99398a55feb1b3c5e49c9a74dd6876c3f7849056d987af285ececab9db75e` (CMBH). The database report returned `state=qualified`, `policy_state=current` for both records, and `page_reader_qualified=false`. Rollback verification returned `PASS: two DOM issuer records replay idempotently; report limits reader to official act records; transaction rolled back` and preserved all public-table rows with snapshot SHA-256 `efd8a0cc8d96a5061eaadf138e1ef4704bd4be21695119dfd8290de1c204a0d1`.

The municipal record does not claim that its C1 anchors passed: the executive institution is a C1.2 seed, and the Câmara is a separate first-party C1.2 seed outside the BH executive directory roster. C1.3 membership receipts are absent for these exact institution rows. The row stores that limitation explicitly; a future directory reconciliation can upgrade anchor evidence without rewriting the retained act observations. The policy's `reader_status.state` remains `act_records_verified_page_reader_unqualified` until page bytes are available.

**Strongest alternative considered:** reuse the C2.1 exact-issue record format with guessed issue pages inferred from A1's PDF screening. Rejected because no retained act/page bodies or page digests bind those assumed locators to the identified issuers and acts.
