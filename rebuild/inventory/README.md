# National source inventory and pilot report

The operator command reads the existing isolated iaia PostgreSQL candidate. It reports what each directory enumerated, which institutions have an evidenced publisher relationship, and which exact pages and event routes passed their checks. The interface is a local CLI. The report has no API, browser interface or scheduled job.

The summary also includes `historical_blind_acquisition`, an immutable metadata receipt derived from the sealed November 9–15 acquisition and independent publication reconciliation. Its checked-in `historical_blind_receipt.json` stores exact source-file SHA-256 references: 29/38 reviewed publications, nine misses, 25/38 credited by the frozen scorer, 498 requests and 148,590,591 response-body bytes. The two confirmed unrelated downloads / 167,821 bytes are a manual lower bound; population totals remain unknown. This archived measurement is separate from current database authority, complete-cohort qualification and later handoff regressions. Complete blind-cohort coverage remains 0/1. Runtime reporting reads the small receipt, not the answer key or evidence corpus.

Run from the repository root with the owner-only iaia application password file.

```sh
python3 -B -m rebuild.inventory.run summary --instance review20261116b --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
python3 -B -m rebuild.inventory.run report --instance review20261116b --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
python3 -B -m rebuild.inventory.run verify --instance review20261116b --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
```

`summary` emits one JSON object. `report` emits UTF-8 JSON Lines with one object per line. A complete export ends with an `end` record containing territory counts for each level. Check the exit status and this record when saving a stream. `--page-size` accepts 1–200 and changes the number of territories read per SQL query. Every page is included in the same export. The verified [operator report and full export](../../docs/verification/dentro-rebuild/c43-inventory.md) are available without a database connection.

## Reading the records

| Record | Meaning |
|---|---|
| `summary` | Database snapshot time, IBGE source retrieval, expected/observed/unresolved counts, the government and workplace rules for each pilot, known source-access limitations and acquisition gaps. |
| `directory` | One reviewed directory section, its latest check, last observed revision and source URL. Each family has a scoped listing status, observed count when available, possible unresolved subtypes and any comparison seeds. |
| `seed` | One C1.2 bootstrap identity with provider, native ID, source, government level, type, provenance and any independently evidenced territorial jurisdiction. |
| `membership` | One current C1.3 source membership, including its directory key, provider, native ID, source group, and all evidenced families. An exact identity match or documented profile link can connect it with a seed. |
| `publisher_act` | One configured issuer/act observation. Authority and exact-page qualification have separate states. A verified page supplies its date, page, origin and digest. |
| `event_check` | Latest stored check for one configured event route. Qualified checks expose exact origins, cross-origin edges, historical identity limits, and any bounded script attachment. |
| `authorization_check` | Latest check for one configured authorization where an external banca has not been named in the reviewed sources. Its dates and evidence apply only to the stated concurso. |
| `territory` | One IBGE ID, name, kind, parent and scoped institution counts. UF rows include statistical locality counts and ordinary municipalities with a current directory. Locality rows identify any structurally inapplicable municipal family. |
| `end` | Records that all three geographic levels were emitted and checked against the source counts. |

A record's `verified` publication state requires proof for that issuer and its stated scope. A `candidate` has an observed provider identity and awaits that proof. A directory family's `candidate` status means that its source lists at least one candidate identity of that type. Individual issuer qualifications appear on the matching member or seed. A `missing` family was compared with a successfully read directory section and was absent there. An `inapplicable` family carries a structural reason. `unknown_inventory` means the applicable inventory remains open. Territories with an unchecked directory or an empty `institution_types` object have no current institutional evidence for the omitted types.

`observed_provider_keys` counts distinct evidenced provider/native IDs. The expected nationwide number and the number still unidentified are null. `publisher_proof_for_observed_keys` has a finite denominator comprising only those known keys. A proved profile link can attach one issuer's evidence to two keys. `verified_publication_issuer_keys` counts each verified issuer once. Type totals overlap when a company is also an indirect employer. Territory summaries keep seeds with a different government owner in `other_ownership_jurisdiction_seeds`. Issuer geography carries no vacancy-location evidence.

The configured denominator for a publisher act or event check comes from [pilot.json](pilot.json) and its referenced source policies. An empty configured set gives 0/0 for that set. The pilot's required full-week and four-year reader windows each remain separately visible. An eligible concurso total, missed-item count, unrelated download count and unrelated bytes require an acquisition run with a defensible comparison or audit. The report uses null when these measurements are unavailable.

Format 2 adds `authorization_check` records. The frozen C4.3 export remains in format 1. `authorization_without_banca` in the summary answers a separate question: has at least one configured route proved this case? `verified` requires both the act and dated employer follow-up, with no external banca identified in the reviewed sources. A verified act by itself cannot establish what happened after issuance. `untested` means no configured example has a recorded check. `unresolved` means one was checked but none has the required proof. The detail identifies the route so an operator can see the evidence or the reason it was withheld. This count adds no eligible concurso, confirmed workplace or IT specialty to the catalog.

## Current evidence and limits

The report starts one read-only, repeatable-read transaction. It validates the latest C1.3 check against the reviewed directory policy and roster revision. A failed check at the same capture time wins over an observed check. The last observed reference stays visible while current memberships are withheld. The C1.2 registry and stored snapshot supply their own seed denominator.

C2.1 checks the current directory-to-seed anchor and the latest overlapping relationship on the reviewed publication date. C2.2 selects the latest issuer/act observation before checking its policy and source identity. Each page must match that exact act source, evidence ID and policy. Migration 0022 backfilled the source digest on earlier proofs while preserving their IDs. The reader supports both ID generations and enforces the source binding for each.

For C4.1 and C4.2 the reporter reads at most one current result per configured route. The policy, current publisher qualification, immutable result digest and origin edges must agree. An unresolved latest check supersedes the earlier success. Body hashes and extracted text were qualified upstream. This readout does not download or re-extract those bodies.

The process uses the existing pinned runtime with a 256 MiB container limit, one CPU and a 180-second command timeout. Each geography page uses the unique `(level, ibge_code)` index and an exclusive cursor. C1 source lists use their import bounds of 1,000 seeds and 2,000 members per directory. Event results are limited to 128 KiB and the upstream maximum of 16 origin keys. Historical result bodies, PDF bytes and page text are excluded from report queries. Only the rebuild modules, neutral input fixtures and named iaia credential are mounted. Verification uses rollback-only fault injection on the isolated candidate.
