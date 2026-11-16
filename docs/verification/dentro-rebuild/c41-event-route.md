# C4.1 · Historical event-specific route

**Status:** implemented and verified on isolated iaia `review20261116b`; no live deployment or independent acceptance is claimed. The operator CLI stores an **event-specific historical consultation route**, not an active concurso admission. There is no API or browser interface. C4.2 browser fallback and C4.3 national reporting remain outside this card.

## Actual official chain and identity

The first TRF6 staff concurso is identified by issuer, first-concurso scope, opening edital number **1**, and act date **10 October 2024** across three distinct primary endpoints: the [DOU issue of 11 October 2024, Section 3, page 149](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=11%2F10%2F2024&jornal=530&pagina=149), the institution's linked opening PDF, and Cebraspe's opening PDF. The DOU page's native act scope starts at that exact edital caption and ends at `2 DOS CARGOS`, excluding neighboring issuers' notices. The institution and banca opening documents each contain the same issuer, opening number and act date. These are native text checks against retained PDF bytes; no saved extracted-text file or answer key is an input.

The [official institution's editais page](https://portal.trf6.jus.br/concursos-2/concursos-servidores/editaisedocumentos/) directly links its opening PDF. That PDF expressly says the concurso is executed by Cebraspe and gives `http://www.cebraspe.org.br/concursos/trf6_24`; acquisition upgrades this published reference to HTTPS without sending an HTTP request. The [official event page](https://www.cebraspe.org.br/concursos/trf6_24) links the retained application bundle. Its literal public API construction supplies the observed event route `https://apis.cebraspe.org.br/cebraspe/eventos/trf6_24`. No browser, JavaScript execution, undocumented endpoint, authentication token or guessed attachment name is used.

That API's `eventoURL=TRF6_24`, event type and attachment filename fields are checked. Its exact listed opening filename is used with the bundle's CDN/path construction to verify the actual attachment endpoint, not merely a named link. The API reports `eventoStatus=Encerrado` and `isInscricaoAberta=false`. Those fields are independently required assertions. The banca opening PDF's first native page verifies the issuer, first-concurso scope, edital 1 and date 10 October 2024; its remaining pages are not qualified here. The institution opening PDF's 77 native pages supply the event URL and explicit execution clause. The immutable policy contains all source-specific names, URL recipes, exact assertions and source bounds; the validator has no institution/banca-name dispatch.

## Homologation and a retained discrepancy

C2.1's exact DOU qualification `9ce965a9f67902058bae8e47267ecde3fd59ebac027b579b9db1c795d75f4e27` is reused. C4.1 freshly captured its same page bytes, digest `120aba06f79735b4faf114d0122041aeb86f8ead7755a064d53b65e943a7f0f3`. The existing institution/directory anchor and reviewed C2.1 policy are rechecked during import and report. This does not extend C2.1's publisher relationship effective interval or continuous reader coverage.

The DOU homologation is edital **14, dated 30 July 2025**, published 31 July 2025, Section 3 page 212. Cebraspe's API explicitly lists `Ed_14_TRF6_24__Homologacao.pdf`; its native caption says **31 July 2025**. Both identify the same issuer, first-concurso scope, number 14, and homologation of the Analista/Técnico contest, but their caption dates differ by one day. The policy and stored result disclose the discrepancy. **Exact homologation act-mirror/date equivalence remains unqualified.** It is not normalized away or used to assert active registration. The independently matching opening edital establishes the event-specific route.

## Persisted provenance and limits

Migrations **0029** and **0030** append check records and source-origin edges. They reuse `dentro_iaia_institution_document`: bytes are keyed once by SHA-256, including the already stored C2.1 page; each observed official URL/time/redirect receipt remains a separate origin linked to its check. Policy, identity rules, verified cross-domain edges, explicit gaps and reader limits are stored separately from raw bodies. Checks and source edges commit atomically. Replaying identical retained observations preserves the same check; it cannot move an older success above a later unresolved check. A failed acquisition retains successful source observations and leaves an unresolved gap rather than qualifying an empty route. Reports withhold a changed policy or invalidated current institution anchor while retaining history.

Capture permits at most 16 configured sources, 3 MiB per body, 24 MiB total, 150 seconds total and four URL hops. Each URL must be an explicitly approved HTTPS endpoint; public DNS addresses are resolved and pinned before TLS, with private/loopback addresses rejected. Redirect destinations are checked before requesting them, including each hop's relationship to the reviewed endpoint list. Encoded bodies, unsupported media, loops and overflow are rejected. No new dependency or running service was introduced. The longer transport and assessment functions keep the single bounded request/receipt sequence and the complete per-source proof decision visible together; their stages are not split into cosmetic one-use helpers.

Qualified reading is restricted to these retained native pages, the public event JSON, and its two exact listed attachments. No continuous date range, exhaustive archive, complete attachment set, missed-item denominator, JS-only browser path, national inventory, active catalog item, extraction-model output, or GPU execution is qualified.

## Exact captures

The nine raw bodies total **3,819,462 bytes**, plus timestamped URL/content-type/redirect receipts in [manifest.json](evidence/c41-event-route/manifest.json). They were captured on 16 November 2026 at 23:08 UTC. Each `.bin` retains the exact original HTML, JSON, JavaScript or PDF bytes; media and full source URLs are in the policy and manifest.

| Source key | SHA-256 |
|---|---|
| `banca-api` | `2906f310b59713e6810868b9b1eb32f098e60b431663629f0a582a51db6e62cf` |
| `banca-event` | `13dc0655aa317fcf145352cdb03b82bffecdf7d81a9538ebb54b33c023f87d6c` |
| `banca-homolog` | `d41c7e98fa15fb2817fcd7647b283eba13a9b9a14411448b342bd527e18f1a2f` |
| `banca-opening` | `1cd8d694cd99fcb5099033d4440127dc482c5669927dd2c7e70ea839291fcecc` |
| `banca-script` | `61ddb55e7dec0937c5532de80007d6f187a5b47bb1a2f4dad89ee0d4709b7fa6` |
| `diary` | `120aba06f79735b4faf114d0122041aeb86f8ead7755a064d53b65e943a7f0f3` |
| `institution-index` | `576281a247eb4cca67e3bbc0bca87a1d4483a698d613387dc053bc06bf1feea7` |
| `institution-opening` | `51576e35efc683e0f9f39181071e99585af4af6427fc93455ad0cecddc821c91` |
| `diary-opening` | `22e725a7ef36b45a1bba894caa8bb513f064a984cbd01ec638f025270cec621a` |

## Verification

All commands ran locally against the existing isolated B11 iaia candidate; the owner-only secret path was `/tmp/dentro-b11-review20261116-2/iaia/app_password`.

- `python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b` returned `PASS: iaia migrations applied=2 total=30`.
- `python3 -m rebuild.events.run verify --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b` returned `Ran 9 tests in 16.080s` and `OK`. The [retained test output](evidence/c41-event-route/tests.txt) covers actual primary-source parsing, unrelated banca API event rejection, synthetic wrong-event/wrong-issuer gaps, foreign-origin rejection before writes, public redirect handling, private DNS rejection, acquisition failure, real PostgreSQL replay/latest-failure behavior, and a late SQL failure rolling back check/origin/content inserts.
- The normal `import` command ran twice and the normal `report` command read the retained result; exact receipts are retained in the evidence directory. Both imports returned check `80b0f0dfba2ed586e86d56684660b2be6e6a4fef88dcfc5fcafb0c002676cabd`, `state=qualified`, nine origins, `qualification_kind=event_specific_route`, `lifecycle=historical_closed` and `active_admission=false`.

The existing pypdf runtime reports missing optional `fontTools` for a DOU CFF font. Native issuer, number, date, event and execution-clause assertions nevertheless matched the actual PDF bytes; no dependency was added.

**Strongest alternative considered:** qualify the route from the institution's named banca link alone. Rejected because a host or link label cannot establish the same event, edital, issuer and act date. The retained opening documents and exact supported API/attachment correspondence provide those independent checks.
