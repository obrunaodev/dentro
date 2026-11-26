# Offline Qwen consultation on iaia

**The archive passed. The consultation failed the amendment-aware answer check.** This was a read-only test of the stable preview on November 26, 2026.

## What was exercised

- Loaded Dentro's existing Qwen3.6-35B-A3B Q4_K_M weights on iaia. BH Maps was using both RTX 3090s. The disposable inference container had two CPU cores, a 25 GiB limit, a read-only model mount, loopback only and zero GPU devices.
- Read the eight original PDFs through localhost:18129. Each byte stream matched the reader's pinned SHA-256. Independent PDF inspection established the expected values and checked all six amendments. The production archive peer had only internal Docker networks. The model could resolve neither official publisher and had no route to a public IP.
- Asked five questions through the public preview. All five returned excerpts, as expected from its current configuration. In a separate read-only process using the deployed consultation code and its live database, routed only the inference call to the isolated model. Kept the deployed search, literal citation validation and second evidence read. Ran once with the configured four-second inference timeout, then again with 120 seconds to separate timeout from evidence selection.
- In a separate control, gave the same model operator-selected archive pages and operative passages, without supplying the expected answers. This checks interpretation once the evidence is available. It does not test automatic retrieval.

## Production retrieval with the real model

With four seconds, all five CPU requests timed out and the consultation returned excerpts. The 120-second diagnostic produced these results.

| Question | Returned result | Independent assessment |
| --- | --- | --- |
| INB, Analista de Sistemas, base salary | Qwen quoted R$ 7.221,00 on edital p. 61. | Correct amount, role and page. |
| INB, same role, lotação | Qwen returned an empty quote. | The search excerpt ended at the role heading. The cities immediately above it belong to another role. The role's own block ends with Resende/RJ, cadastro de reserva, on p. 61. |
| INB, final registration deadline | Qwen quoted November 11 at 16:00 from edital p. 7. | Obsolete. The second retificação, p. 1, moved it to November 18 at 16:00 Brasília time. November 19 concerns payment. |
| Unimontes História, Professor de Educação Superior, code 01, base and total pay | Qwen returned an empty quote. | The retrieved pay-table snippet did not contain the Doutor VI row. On opening p. 5 the 40-hour row gives R$ 4.831,81 base and R$ 8.257,49 total initial remuneration. Annex I, p. 48, identifies the vacancy. |
| Unimontes História, same vacancy, current campus | Qwen returned an empty quote. | The selected snippets came from introductions to amendments 2–4. Amendment 1, p. 1, replaces Montes Claros with Janaúba. Amendment 2, p. 2, expressly preserves that change. Amendments 3 and 4 concern other matters. |

The diagnostic budget produced one correct answer, three abstentions and one superseded answer. Every returned citation, including the superseded one, matched the precise character offset on the pinned archived page.

## Why an authentic citation gave a wrong answer

At INB revision 9, the live consultation query admitted the opening PDF alone. Both amendment PDFs were available in the reader and indexed, but their signed catalog entries had neither an organizer-event proof nor the independent source fields checked by the consultation code. At Unimontes revision 7, all five PDFs were admitted. Search ranks short text windows and gives the model up to three passages. These omitted the applicable pay row and campus correction. The application model can return a single literal passage, which cannot demonstrate a chain of amendments across multiple documents.

Before presenting an answer as current, resolve the verified role and the latest change to the fact, and allow citations to each supporting page. If a retained amendment has not cleared the consultation's provenance checks, expose that gap and withhold the affected answer. Increasing the timeout alone already reproduced a wrong answer here.

## Qwen with independently selected archived evidence

For INB, the control received the full archived page 61 and all six amendment pages. It answered R$ 7.221,00 for 40 hours, Resende/RJ, registration closing November 18 at 16:00, and boleto payment by November 19. It cited the opening p. 61 and the second amendment pp. 1–2. All citations matched those pages after normalizing whitespace. Its salary quotation matched the stored characters exactly. The short city quotation occurs twice on page 61. The occurrence inside the target role begins at zero-based character 1476, between the Analista de Sistemas heading and the next role. A page and city phrase alone cannot resolve the row reliably.

For Unimontes, the control received the pay and vacancy pages and operative passages from all four amendments. It correctly cited the first correction and the second amendment's confirmation of Janaúba. Its city citations matched after whitespace normalization. On the pay question it incorrectly said code 01 lacked a specified level. Its pay quotation reordered table columns and failed literal verification, even with whitespace normalized. The original vacancy table identifies that row as Doutor VI.

A separate table check used the exact original question specifying Doutor VI, the pay table on p. 5 and the vacancy table on p. 48. Qwen returned R$ 4.831,81 base and R$ 8.257,49 total, cited both correct pages and copied the applicable pay row at exact character offset 883. This positive control required operator-selected evidence.

## Operational verification

All 56 pre-existing containers were running with the same IDs after removing the two test containers. The existing source-recheck and database-backup containers recorded four and three additional restarts, respectively. Their baseline restart counts were 171 and 13,623. The test issued stop commands only for its two disposable containers. BH Maps retained its process and GPU access. The stable preview returned HTTP 200 after cleanup.

## Archived pages

- [INB salary and lotação, p. 61](http://localhost:18129/?edital=fbf742d3-1f70-485c-9d9c-d16c6db98fe7/703cdf235acf959bbcabfc2cc9977548cf03d51208cbeac1963298051f1dc4a6&pagina=61&versao=9f7ae27502f7a61adfefa45a13b5b025cee148162bac11551acdcd2b20174c47)
- [INB amended registration deadline, p. 1](http://localhost:18129/?edital=fbf742d3-1f70-485c-9d9c-d16c6db98fe7/afd609ae000115428a13ffe68feee1513885df63383ee97c030f8b5c35f45a7f&pagina=1&versao=1b1ef5210b4e0422d8dd9683db7f676323889f90129f70aa6bbdf9d0f90518bb)
- [Unimontes pay table, p. 5](http://localhost:18129/?edital=6fe33668-0bab-4fa8-b575-9543fc5a8395/437fa7561b4f2ed3dc653c8e631fe94bb2b67e745d619bcad27d7b0ef7d99eaf&pagina=5&versao=0dbdfa6d53d698db58a37ff4306ae124c4742f70f0cf0d184a8942e1b1b68092)
- [Unimontes História code 01, p. 48](http://localhost:18129/?edital=6fe33668-0bab-4fa8-b575-9543fc5a8395/437fa7561b4f2ed3dc653c8e631fe94bb2b67e745d619bcad27d7b0ef7d99eaf&pagina=48&versao=0dbdfa6d53d698db58a37ff4306ae124c4742f70f0cf0d184a8942e1b1b68092)
- [Changed campus, p. 1](http://localhost:18129/?edital=6fe33668-0bab-4fa8-b575-9543fc5a8395/eb7dc5a9d16d831e0ef0f6f03606a14958a927287363f199cee75d643ba376e4&pagina=1&versao=203ba3ccb2319d0f8fd729d14399d059a4ac1cd68d7a5e43807afeee4870a4fc)
- [Confirmation of Janaúba, p. 2](http://localhost:18129/?edital=6fe33668-0bab-4fa8-b575-9543fc5a8395/b3d83f06cc5c306112eb625082f87baa7026bf76fe1b0511fb731fc73da5c00c&pagina=2&versao=3dd542bb503e5a2a32bcae092d8f324418d12b35501efb347c2980823aafa489)

The [verification receipt](evidence/qwen-offline-role-citations-20261126.json) includes the questions, model outputs, hashes, page checks and service comparison.
