# Blind Federal, Minas Gerais and Belo Horizonte delivery audit

Both runs used the configured official roots on iaia, separate PostgreSQL databases and fresh evidence directories. The November answer key was loaded only by the offline evaluator after acquisition. Both runs attempted all 38 configured root/date checkpoints.

| Window | Publisher listings complete | Other checkpoint status | Output |
| --- | --- | --- | --- |
| November 9–15, 2026 | DOU 5/7, Minas Gerais 7/7, DOM 7/7 | 14 partial and 1 blocked across the 38 checkpoints | 36/38 benchmark acts rediscovered |
| October 19–25, 2026 | DOU 6/7, Minas Gerais 7/7, DOM 7/7 | 17 partial across the 38 checkpoints | 94 retained publisher bodies checked. The configured notice handoff produced zero eligible documents. |

The November run rediscovered 8/10 Federal, 13/13 MG and 15/15 BH benchmark acts. Two existing UFMG/ICB notices were missed during fresh institutional discovery. The institutional run recorded a timeout and an incomplete traversal. Federal listing coverage was incomplete on November 10 and 14 and on October 19 in the unseen week. Câmara coverage remained partial, including budget exhaustion and an unqualified recruitment publication window. Counts of Diário listings include publications unrelated to concursos and do not measure concurso recall by themselves.

The stable catalog held 45 current and 5 historical entries with unique identifiers across both surfaces. The restricted FGV appeal-response listing was discovered but its content requires authentication. SEJUSP's amendment was verified separately against the same edition URL, date and document SHA-256 in the acknowledged signed snapshot because its audit alias points to the date listing. That yields 35 fresh discoveries traced to single catalog associations. The two missed UFMG/ICB acts remain in their already published contest.

## Delivery fix and verification

The Minas Gerais daily reader now passes settled handoff artifacts directly to the signed notice publisher. The path verifies the opening PDF, the official listing and the notice bytes before accepting an update to an existing signed concurso. The publisher holds conflicting bytes and coalesces an already published document under a changed listing caption. Matching by title alone would admit wrong documents when an órgão runs several editais concurrently.

- Implementation commit `2a1872f`. Isolated PostgreSQL verification reported `Ran 125 tests` and `Ran 16 tests`, both with `OK`.
- In an isolated API with a real EMATER opening and newly discovered official notices, the helper queued three revisions. Signed HTTP delivery and replay produced one contest at revision 4 with four acts and zero duplicate acts.
- Replaying the fresh November acquisition against the stable authority returned three `replayed` results for EMATER at revision 6, sequence 402. The unseen week yielded zero referrals in the configured MG handoff lane, so it did not demonstrate a new automatic stable catalog update.
- The stable scheduler was kept running on its existing release. No service was restarted for this audit. Federal and BH acquisition coverage still needs work independently of this MG delivery change.

The retained run IDs are `958ad4eba8fedf08eab85cd8da32e415b0f3645c9ed18a8fd8d800bb0762fcd8` and `ac42b783a8821d6d41f4b5b63bec22a41881587dacc6383d07b51f78747df58c`, respectively.
