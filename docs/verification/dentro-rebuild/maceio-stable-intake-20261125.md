# Maceió shared intake on the stable crawler

On November 25, 2026, the stable preview received the Guarda Civil opening and its amendment on the same concurso, ID `25a07e22-2285-4ec4-ac60-63f9246c0fe7`. The public browser displayed **1 concurso · 1 órgão** for the Maceió search under Todas as áreas. Expanding Publicações oficiais showed two links. [Filtered catalog](http://localhost:18129/?area=todas&q=Macei%C3%B3)

| Official publication | Native listing page | Signed sequence | Catalog revision | Occurrences after replay |
| --- | ---: | ---: | ---: | ---: |
| [March 4 opening](https://www.diariomunicipal.com.br/maceio/materia/302E335F) | 1 | 562 | 1 | 1 |
| [April 29 retificação](https://www.diariomunicipal.com.br/maceio/materia/BFAF116F) | 6 | 563 | 2 | 1 |

## Live proof

- Starting at the official municipal homepage, the qualification followed the Diário and verified the Prefeitura entity in the publisher's search form. The historical reader received only the verified route and the two dates from the earlier isolated exercise. The stable reader made live HTTP requests from iaia in native publisher order. [Municipal root](https://maceio.al.gov.br/)
- March 4 had four listing pages, 81 originals and 13 leads. April 29 had nine listing pages, 203 originals and 25 leads. Both day checkpoints finished with zero acquisition gaps. The normal queue admitted the two acts above and held the other 36 screened leads. Coverage of later acts and current registration status was outside this check.
- Repeating both date runs created zero new checkpoints. The existing signed sender posted both envelopes again after revision 2 was visible. The receiver returned the original signed acknowledgment for each, and iaia recorded both replay outcomes as `duplicate`. The sender had acknowledged all 563 allocated messages.
- Before and after signed replay, an anonymous API read across the current and closed lists found one matching contest at revision 2 with one occurrence of each official URL. The browser independently showed **Edital 1/2026** and **Retificação BFAF116F** under Prefeitura Municipal de Maceió. TI remains unconfirmed in this entry.
- Daily enrollment was enabled. Its first scheduled check processed the November 24 listing, and the next scheduled date was November 26. The historical runs used separate checkpoints and did not move the daily schedule.

## Deployment boundary

The source worker and official act intake worker received release `6bc9fb2` over their existing stable runtime trees. Existing deployment-specific reader behavior and the shared evidence directory were preserved. Nine original-verification tests passed against the staged runtime. The iaia migration ledger advanced from 160 to 162 and a second pass applied zero migrations. Browser scope commit `8678f73` added the single Maceió municipal territory to the public preview. Two scope tests passed.

Only these two workers and the browser API were replaced. The public endpoint briefly returned HTTP 502 during the browser API replacement, then returned HTTP 200. The sender, receiver, databases, web server, Cisca and BH Maps retained their running identities. The existing database backup container restarted independently during the observation window. Release overlays, prior Compose commands for rollback, and before/after inventories are retained on iaia under `/home/iaia/dentro-shared-intake-6bc9fb2.xSPKSBmX`.
