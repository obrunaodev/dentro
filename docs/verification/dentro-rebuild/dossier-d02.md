# D02 · Official organizer event resolution

The candidate resolves the organizer event from the current D01 approval. It stores one receipt per attempt in `dentro_iaia_dossier_event_resolution`, keyed by the canonical contest, evidence generation and attempt number. The receipt includes the approved source digest, literal links and their targets, request provenance, the event identity or a pending reason, and the approval coordinates. Resolved events move the queue to `event_resolved`. A pending event can retry within the D01 attempt budget. A new approved generation fences any earlier worker and retains the older proof for audit.

The isolated worker command is `python -m rebuild.listings.contest_dossier --artifacts DIRECTORY [--directories FILE]`. This replaces the undeployed combined worker's `--policy` invocation. Use `--directories` for reviewed institutional roots and path bounds. The pilot configuration supplies official institution roots and contains no organizer event URLs. A configured JavaScript-only institution directory can use the existing browser worker with exact grants. The card added no attachment reads from organizer download endpoints, inventory origins, extraction jobs or catalog entries. The event proof is backend-only.

## Blind publisher scan

The reader received existing source configuration, one date per run, and `blind=True`. The comparison used D00 after acquisition. Listed publication counts include all acts returned by each source, irrespective of concurso relevance.

| Configured source and date | Listed | Act or portal evidence rediscovered | Remaining gaps |
| --- | ---: | --- | --- |
| Federal publication discovery, October 9, 2026 | 3,661 | DOU `737675154`, CGU Edital 1 | No gap in this publisher listing checkpoint. |
| Belo Horizonte DOM, July 7, 2026 | 96 | DOM `486117`, HOB Edital 01/2026 | The native PDF tool was unavailable on the scan host. |
| Belo Horizonte executive recruitment, July 7, 2026 | 10 | HOB Edital 01/2026 employer listing | Six gap entries, including an attachment date, incomplete archive coverage and a transport timeout. |

Checkpoint digests in table order were `f6efb9c9ae9e3edf510bc825bc6aa4cb626ac611fe35c8330d9098cc5a5eb98c`, `2db92b494193cb84fec2840d824231ebde23eb8fb3bac04ea515389602f9b538`, and `25179b51a76aa09386e8c2033c0443c1af1ec5ecccaef05cb65bdddd08fe07ed`. The scans rediscovered the publisher and employer records. They did not create approvals.

## Exact event gate

Fresh public HTTP calls started from the approved HOB source and the retained CGU approval article. The organizer requests followed the referrals recovered from those artifacts. The call limits excluded organizer attachment URLs. The responses were replayed through the worker in a rollback-only transaction against the isolated D01 PostgreSQL database with the exact accepted rows and legacy artifacts. Both worker receipts passed an independent recomputation of their canonical JSON digest. Each completed queue row returned `idle` on a second claim, and each contest had zero inventory origins.

| Case | Canonical contest | Act revision / evidence generation | Organizer event | Approved referral artifact SHA-256 |
| --- | --- | --- | --- | --- |
| HOB | `819e09a4-89d7-4db9-b69b-3ccbcddddd81` | 1 / 1, verified act only | IBGP `708` | `0bda0a0c02e07bf30e7dcdc054650e1129dfa42f7d47b1815a5a312c2e81dcd4` |
| CGU | `ecab1be6-4e77-47ee-b415-adb2e423ce93` | 2 / 2, verified act plus exact legacy full edital | Cebraspe `3392`, `CGU_26_AFFC` | `df9b11de9e9419a9165c7e6cfc679077581b335aca34d61ba89324f15769ec63` |

HOB's act records the exact DOM-to-employer relationship. The worker scanned the first eight pages of the 52-page approved employer PDF for referral clauses and recorded that range. It matched the organizer's exact issuer and edital in the public index and event detail. CGU's retained DOU source supplied the event referral. The public Cebraspe feed agreed on issuer, career, year, and original edital number.

The isolated run returned `PASS: iaia migrations applied=2 total=139` and `PASS: iaia migrations applied=0 total=139`. The focused suites returned `Ran 49 tests` and `OK (skipped=1)`. The skipped organizer outage test required an existing Poppler runtime. Wrong issuer, career and edital, competing event IDs, relative hrefs, same-event and cross-scope redirects, exact browser grants, an explicitly linked later appointment, and stale-worker fencing were exercised by tests. The later appointment and browser handoff used fixtures. The two official cases used supported public HTTP readers.

A host-only referral match would admit a different opening from the same organizer. The event adapters check the stable ID and exact approved opening, and directory links must share the same document row with the exact gazette backlink. Unsupported representations or ambiguous relationships keep an explicit pending reason.

## Retained approved act originals (2026-12-07)

An act-only contest used to re-download its approved source on every attempt and stop at `approved_act_body_changed` unless the live bytes still matched the accepted SHA-256. On iaia that held 9 contests: five PBH concurso pages, three DOE-SP editais and one Diário Municipal (SIGPUB) article. Their stored originals and fresh fetches differed only in the page shells: new stylesheet cache tags and renamed PBH menu items, and a stylesheet version and New Relic token in Maceió. None of the edital text had changed. DOE-SP could never match: the accepted original is the API record (`do-api-web-search.doe.sp.gov.br/v2/publications/{id}`), while the recorded public page is a script shell.

`act_source` now reads the original retained in public storage under the accepted digest, which the store verifies on read, and no longer requests the act. The retained URL is granted and marked as seen, so links printed in an appointment can still be followed with it as their parent. PDFs and DOU articles are read as before. `dossier_act_pages` reads three page originals: a DOE-SP API record only for the public page its `slug` names; a PBH concurso page only through its single concurso item in the `view_noticia_pbh` block, since the portal menus alone carry hundreds of unrelated links; and a SIGPUB article through the existing `source_sigpub.original_text`. Any other page stays `approved_act_referral_representation_unsupported`; a missing original is `approved_act_original_unavailable`. A read-only check beforehand found the original retained for every act-only opening (72) and appointment (5) in the queue.

A read-only run on iaia resolved all 84 queued contests with release-20261207a and with the change (`act-source-retained-base-20261207.jsonl`, `act-source-retained-new-20261207.jsonl`, probe `act_source_retained_probe.py`):

| Contests | release-20261207a | With retained originals |
| --- | --- | --- |
| PBH ×5, DOE-SP ×3, Maceió | `approved_act_body_changed`, or a timeout | `organizer_destination_missing` |
| HOB 01/2026 | `transport_TimeoutError` | resolved, IBGP `708` |
| UFMG 1631/2026, PBH SME 01/2026 | certificate error, timeout | `organizer_destination_missing` |
| 12 SC câmara editais on `diariomunicipal.sc.gov.br` | `event_route_outside_qualified_scope` | `approved_act_referral_representation_unsupported` |
| The other 60 | unchanged | unchanged |

None of the nine changed originals names a supported organizer: the PBH items link only DOM acts and portal PDFs, SP-Águas names FGV, Maceió names FUNDEPES and UFAL, and the two CETESB editais carry their text in a PDF attachment that the API record names but does not contain. The SC câmara pages need a reader for that publisher's article markup before their referrals can be read.
