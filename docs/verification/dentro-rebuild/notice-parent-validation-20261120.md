# Notice-to-opening verification on iaia

The candidate keeps an opening PDF referral even when it predates the notice window. It rechecks the opening's exact URL and PDF digest against the current authority and confirms each dated notice against its retained event listing and PDF. The verifier reports ambiguous matches as held. Its output is read-only. It supplies proof for catalog publication, which still needs a signed delivery path for these notice groups.

## Official-root replay

The November 9–15 run used 14 official roots and a disposable PostgreSQL 16 database. Acquisition had no access to the frozen benchmark. The full export completed 38 source tasks with 16 checked, six verified empty, 12 partial and four blocked. Its SHA-256 is `98cc2cb7d9c4a886e41a503ef270480553c269a0734b9f3e6cc1e63e951c71af`. All checkpoint digests matched. The offline benchmark recovered 36/38 acts, Federal 8/10, Minas Gerais 13/13 and Belo Horizonte 15/15. The acquisition retained 491 stable municipal publication rows. Three of the 21 publisher-day checks reported partial federal coverage.

| Source | Verified result | Remaining publication gap |
| --- | --- | --- |
| EMATER | The live original matched SHA-256 `a9652ad6908191c1f3766b20386bcfb732de1b646fb22d68312feb00ef3c9316` and reviewed opening `3592a946-7260-4722-a7d8-09ba00badbe9` for existing contest `8d509c0b-ea2e-4ceb-a4e9-495519c10f3f`. All three dated annexes resolved to that same opening. | The existing parent is a legacy reviewed record. The candidate emits a verification receipt. The stable catalog still needs delivery of the verified notice associations. |
| INB | The official source chain reached the FGV event and recovered four public notice PDFs and one restricted appeal listing. It found the consolidated Edital 01/2026 through the event page. | The catalog has no reviewed opening matching the exact source and bytes. The restricted appeal body remains unavailable to public acquisition. |
| Belo Horizonte | Thirteen DOM notices yielded exact cited órgão, edital number and year, including appointments, reclassifications, revocations and a validity extension. | Headings are leads. Each must be supported by its official notice and an approved parent before publication. The two procurement notices require a separate contract reference. |
| UFMG/ICB | A transient timeout requeues the same allowed URL once and charges it against the original request, byte and time budgets. | After verified TLS, the live host still sent zero HTTP bytes. Both ICB benchmark acts remain unverified in the rerun. The bare and alternate host checks also timed out. |

The strongest alternative was joining notices by edital number and organizer name. We rejected it because separate agencies can reuse the same number and the publishing agency can differ from the cited employer.

The crawler and transport regression suite reported `Ran 75 tests in 3.189s` and `OK`. The isolated PostgreSQL suite reported `Ran 11 tests in 0.160s` and `OK`. The latter verifies exact parent resolution, cross-event rejection, replay without duplicate links and preservation of a finalized contest. The EMATER operator command was also exercised against the current approved proof on iaia. All previously running container IDs were present after the audit. The stable preview returned PostgreSQL readiness.
