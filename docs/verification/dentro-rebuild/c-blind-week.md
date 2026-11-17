# Phase C · Blind pilot week, November 9–15, 2026

**The isolated crawler returned evidence for 29 of 38 labelled publications (76.3%). Nine were missing.** The unchanged A1 scorer credits 25/38 (65.8%) after mapping public evidence; the other four are explained below. Only 13/38 matched directly by emitted URL without an evaluator. These are **publications**, including amendments and historical acts, not 29 new or eligible concursos.

| Area | Confirmed in blind evidence | Credited by unchanged scorer | Missing from evidence |
|---|---:|---:|---:|
| Federal | 4/10 | 3/10 | 6 |
| Minas Gerais state | 10/13 | 7/13 | 3 |
| Belo Horizonte municipal | 15/15 | 15/15 | 0 |

## Day by day

Cells are **confirmed / expected** publications. A dash means the frozen list has no publication to score that day; it is not a territorial negative. The last three columns show separate measures of what each publisher listed. A federal listing row, an MG caderno and a BH edition are different units. Counts include advertised extra editions.

| Official date | Federal | MG | BH | DOU listing rows | MG cadernos | BH editions |
|---|---:|---:|---:|---:|---:|---:|
| Mon 9 | 2/2 | — | — | 3,490 | 0 | 0 |
| Tue 10 | 0/2 | 0/3 | 1/1 | 3,862 | 3 | 1 |
| Wed 11 | 1/5 | — | 1/1 | 3,727 | 3 | 2 |
| Thu 12 | 1/1 | 4/4 | — | 3,307 | 3 | 1 |
| Fri 13 | — | 6/6 | 9/9 | 3,171 | 3 | 1 |
| Sat 14 | — | — | 4/4 | 0 | 4 | 2 |
| Sun 15 | — | — | — | 0 | 0 | 0 |

The UFU amendment is counted **once**, on the earliest frozen publication (institutional bulletin, Nov 12). The crawler actually saw it in the **Nov 13 DOU**, issue 214, section 3, p. 71. Thursday's 1/1 is weekly evidence credited to the reference date; it is **not** proof of same-day detection. All seven dates were queried. The DOU section/date responses and advertised extras, MG date responses and cadernos, and BH date responses and summaries qualified for **21/21 publisher-day listings**. The other **77 institution/directory-day records remain partial**. The two IBGE roots establish geography; they are not publication readers. [Daily scores and source status](evidence/c-blind-week/evaluation/daily.json) · [Original per-route records](evidence/c-blind-week/acquisition/coverage.jsonl)

## What was missed

| Origin needed | Publications absent | What the blind run actually did |
|---|---|---|
| INB → FGV event page | Nov 10 extension communiqué; Nov 11 fee-waiver denials, approvals and appeal-response listing (4) | Found the second amendment in the DOU. That is a different act. The run did not enumerate the banca event page or obtain these four records. The restricted appeal response requires listing evidence only. |
| UFMG → ICB department concurso page | Notices 1700 and 1705 for edital 1631, Nov 10 and 11 (2) | The run did not ingest this department's dated documents. Reading unrelated UFMG acts in the DOU does not identify these notices. |
| EMATER → organizer → individual annexes | Preliminary reservation, special-condition and registration lists, Nov 10 (3) | The crawler retained the notice on MG caderno 331306, p. 39 (candidate 1750), announcing where to consult the lists. It did not collect the three linked publications. The notice is not a substitute for any of them. |

**The observed gap is the handoff from a notice to the official event page and its attachments.** All 1,946 candidate records came from the three gazette readers. The bounded institution pass followed some official links but did not turn institutional or organizer listings into dated candidate records. Repeated gazette polling alone cannot fix these misses. A separate screening weakness was observed: five fetched federal body responses contained generic screening terms absent from the metadata used to emit candidates. Those were not added after scoring; this does not demonstrate five additional missing benchmark acts.

## Why the two scores differ

Thirteen dedicated BH act URLs matched directly. Offline comparison credited **12 more** through documented public identities: three federal (ENAP 300 and 301 and UFU PROGEP 200), seven MG and two BH. For example, [ENAP 301](https://www.in.gov.br/web/dou/-/edital-enap-n-301-de-6-de-novembro-de-2026-742661933) matches the original DOU reference behind the banca's print by issuer, number, date, section and page. The BH records headed simply *Termo de Autorização* and *Extrato* matched through the saved PDF passage, issuing body, edition and unique act entry in the saved summary. We did not credit a title or an entire issue as an act. The translated URLs are evaluator identities; they do not imply the crawler fetched those URLs.

Four further acts have positive evidence but received **no frozen-scorer credit**:

- **Unimontes editais 25 and 27:** both published their **3rd** amendment. **Edital 17:** it published its **5th**. The geographic answer key and the official publication agree. The generated scorer calls all three the **4th** amendment at those same pages. Candidate 1855 contains edital 25 on printed p. 75; candidate 1789 contains editais 27 and 17 on p. 63. We did not submit a knowingly wrong locator or alter the frozen key.
- **INB, 2ª Retificação do Edital 01/2026:** candidate 1573 contains the issuing company, amendment ordinal, original edital number, act date, official publication date and changed registration terms in [the original DOU listing](https://www.in.gov.br/web/dou/-/edital-de-9-de-novembro-de-2026-743676979), section 3, issue 212, p. 104. This identifies the published act. The scoring key accepts the FGV PDF and does not enumerate this original DOU URL. We have not verified that PDF's full contents or equivalence of all pages.

[All 38 decisions](evidence/c-blind-week/evaluation/expected.json) · [12 locator translations](evidence/c-blind-week/evaluation/translations.json) · [Four uncredited cases and exact evidence](evidence/c-blind-week/evaluation/exceptions.json) · [Unmodified scorer output](evidence/c-blind-week/evaluation/score.json)

## Acquisition cost and boundaries

- **498 requests; 148,590,591 recorded response-body bytes**, counting retries, not wire traffic. HTTP status: 279 successful (200), 18 unauthorized (401), 50 not found (404), 113 gateway failures (502), 38 with no recorded HTTP status. These are requests, not 219 distinct broken sources. Bounded retries and alternate official routes recovered the date listings. All 14 roots were requested; every logged request has a parent chain back to its own root. [Request cost by source](evidence/c-blind-week/evaluation/requests.json) · [Root-chain check](evidence/c-blind-week/evaluation/root_chains.json)
- **1,946 leads:** 1,525 federal acts; 217 MG pages; 104 BH acts and 100 BH pages. Of these, 450 are body/page evidence and the rest are metadata. Twenty-two candidate rows carry the evidence used for 29 identities: one MG page can contain several individually numbered acts. The other 1,924 rows are not credited to a new benchmark identity. They can include duplicates, other real concursos and irrelevant publications. They are not 1,924 false positives. No admissions were made.
- At least **two full downloads / 167,821 response-body bytes** were outside product scope: temporary simplified hiring and undergraduate student admission. These are individually verified examples, not a population estimate. Total unrelated downloads/bytes and the total number of eligible concursos remain unknown. [Sample with request IDs](evidence/c-blind-week/evaluation/relevance-sample.json)
- **No classification claim:** the 82 classification controls / 212 fields were not exercised. The original scorer exits 1; 13 of its publication identities were not credited and the control fields were not supplied. No working-location, IT career, eligibility, catalog-admission or browser behavior is established.

## Reproduction and release decision

The worker started from the neutral roots and frozen local dates. Neither the answer files nor event-specific fixtures were supplied to acquisition. The receipt includes operator-assisted derivation of official reader URLs from public links/scripts. It can replay that finite discovered URL plan; it is not an autonomous production reader for future weeks. No GPU or production database was used.

Acquisition sealed **00:57:00 UTC Nov 17**; independent seal **00:57:28 UTC**, before act-by-act reconciliation. The acquisition manifest SHA-256 is `5cc6028af4fefb52026b11e248f3e32c7759481b7ec400a31cbc52805c8e8ab9`. The network was not rerun to recover missed labels. Offline verification checked **287 files and 498 request records**; the independent seal includes the acquisition manifest itself as file 288. [Acquisition manifest](evidence/c-blind-week/acquisition/freeze.json) · [Independent seal](evidence/c-blind-week/evaluation/seal.json) · [Offline verification commands](evaluation/README.md)

**Phase C remains open.** The result supports linking a discovered notice to its official órgão/banca event list, following the dated individual attachments and reporting an explicit gap where that enumeration fails. The next blind measurement should use an unseen interval. Feeding these nine known URLs back into this test would check a regression, not measure discovery.
