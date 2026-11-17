# Date-range crawler on iaia · 2026-11-17

Two separate PostgreSQL 16 candidates applied all 72 iaia migrations. The crawl used bounded CPU-only worker containers with separate credentials, storage and official source inputs. Neither candidate publishes a database port. Code, evidence and the command wrapper are on iaia under `/home/iaia/dentro-date-range.R4Z6StTr`. The evaluator and original answer key are stored outside the crawler mounts. The runtime accepts the selected date range and source policies. It has no scheduled execution or browser publishing path.

| Result | November 9–15 historical recheck | November 2–8 unseen acquisition |
|---|---:|---:|
| Gazette dates with complete listing proof | 21/21 | 20/21 |
| Stable DOU publication rows in the exported results | 17,557 | 12,929 |
| Stable BH native acts in the exported results | 491 | 389 |
| MG cadernos in the exported results | 16 | 12 |
| Institution-window scopes with unqualified date coverage | 9 | 9 |
| Content-addressed bodies independently rehashed | 138 | 109 |

The historical evaluator matched **38/38 expected publications** (Federal 10, MG 13, BH 15) and **9/9 prior misses**. Exact current link, publication date, row or provider identifier and supporting digest establish the handoff matches. Six of the nine include exact PDFs. The FGV response was verified from its dated restricted listing. Two EMATER entries were verified from dated listings and remain above the handoff response limit. The archived blind result stays 29/38. The historical recheck included independently reviewed INB and UFMG homepages and verified EMATER notice scope. The unseen run used the original 14 official roots, protocol settings, TLS chain material and explicit new dates.

The unseen first pass observed an MG HTTP 401 on November 2 and timeouts for DOU Section 3 on November 6. The published anonymous session allowed the exact MG lookup to return a verified empty response. The DOU retry timed out during reader discovery, so the export preserves the first attempt's verified partial evidence. It includes 1,095 DOU acts for that date across the completed sections and extras, with Section 3 unresolved. The independent check verifies available receipts and inventory. It has no independent answer key for the unseen week.

The MG and ICB hosts omitted issuer intermediates. Both supplements match a reviewed certificate fingerprint, validate to an existing system root and are confined to the named host for the worker process. The ICB certificate and official leaf passed OpenSSL verification with the hostname checked. [Sectigo issuer reference](https://support.sectigo.com/Com_KnowledgeDetailPage?Id=kA0Uj0000005KHR)

| Evidence | SHA-256 |
|---|---|
| `historical/checkpoints.jsonl` | `e6afb0426c7c1cf44578f99c7fbe996ecaff868bb88c0874b9d467ada2d2fe0d` |
| `unseen/initial-checkpoints.jsonl` | `c245c666dec7b7431ccce767bd2d7de8fbf5f9a8468154b6e08610006f96041b` |
| `unseen/checkpoints.jsonl` | `74ad09baac95b8fd9a7d5b7cb30460627b7114008b547d736b9e4416b3dc0e2c` |

The pinned iaia runner reported `Ran 29 tests in 0.039s` and `OK`, including real PostgreSQL resume, retry and prior-evidence preservation. The local reader and handoff suite reported `Ran 45 tests in 5.432s` and `OK`. The independent evaluator reported `Ran 21 tests in 0.020s` and `OK`. An offline replay of the completed unseen run reported `new_checkpoints: 0` and preserved its partial DOU evidence.

The service comparison examined 1,442 original containers, including stopped containers. The only observed difference was the existing Dentro database-backup container's recurring restarts, from 2,304 at baseline to 2,343 at comparison. The crawl commands operated on the two candidate projects and their worker containers. No GPU was assigned.
