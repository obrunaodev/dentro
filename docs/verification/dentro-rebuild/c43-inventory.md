# C4.3 · National institution inventory and pilot qualification

**Implemented and tested on the isolated iaia PostgreSQL candidate.** The inventory covers all 5,603 imported IBGE territories. Four current directory sections yielded 153 memberships. The national number of employers is unknown. Three issuers have a qualified publisher relationship for specific acts. The complete export contains every territory, observed institution record and scoped source check. [Download the report](evidence/c43-inventory/national-inventory.jsonl.gz) · [Operator guide](../../../rebuild/inventory/README.md)

## National denominators

The report snapshot was taken at **23:56:26 UTC on 16 November 2026**. The most recent IBGE source retrieval in that snapshot was **18:34:25 UTC**. The directory records carry their own check times and source digests.

| Unit measured | Expected | Observed | Unresolved |
|---|---:|---:|---:|
| IBGE regions | 5 | 5 | 0 |
| Federative units | 27 | 27 | 0 |
| Statistical localities | 5,571 | 5,571 | 0 |
| UFs with at least one current directory scoped directly to that UF | 27 | 1 | 26 |
| Ordinary municipalities with at least one current directory scoped directly to that municipality | 5,569 | 1 | 5,568 |
| C1.2 configured bootstrap keys | 11 | 11 | 0 |
| C1.3 configured directory sections with a current successful check | 4 | 4 | 0 |
| Provider/native keys in the institution inventory | Unknown | 162 | Unknown |
| Known provider/native keys with issuer-specific publisher proof | 162 | 4 | 158 |
| Distinct employers nationwide | Unknown | Unknown | Unknown |

C1.2 supplies ten institutional seeds and one Prefeitura site-owner candidate. C1.3 supplies 96 MG structure rows, 48 BH executive rows, six federal regional court profiles and three Senate Interlegis examples. Two BH provider/native IDs occur in both the seed and membership sets. The count of 162 retains each distinct key. TRF6 has a numeric seed and a separately keyed CNJ profile linked by explicit directory evidence. This accounts for two of the four publisher-linked keys. SMFA and CMBH each have one, giving **three distinct verified issuer keys**. Similar names and shared hosts do not establish an identity link. [C1.2 provenance](c12-institution-seeds-verification.md) · [C1.3 reconciliation](c13-directory-reconciliation.md)

### UF and locality

The full report lists all 27 UFs and 5,571 statistical localities by IBGE ID, name and parent. Below, each UF is followed by its statistical locality count. The last column measures whether an ordinary municipality has any current directory. Even a municipality with such a directory can have unidentified institutions.

| Region | Statistical localities by UF | Municipalities with a scoped directory / municipalities |
|---|---|---:|
| Norte | AC 22, AP 16, AM 62, PA 144, RO 52, RR 15, TO 139 | 0 / 450 |
| Nordeste | AL 102, BA 417, CE 184, MA 217, PB 223, PE 185, PI 224, RN 167, SE 75 | 0 / 1,793 |
| Sudeste | ES 78, MG 853, RJ 92, SP 645 | 1 / 1,668 |
| Sul | PR 399, RS 497, SC 295 | 0 / 1,191 |
| Centro-Oeste | DF 1, GO 246, MT 142, MS 79 | 0 / 467 |

MG has a directly scoped state-government directory, and Belo Horizonte has a directly scoped municipal directory. The remaining 26 UFs have unknown state/district institutional inventory. The remaining 5,568 ordinary municipalities have no current directly scoped municipal directory. Brasília is the DF statistical locality, and Fernando de Noronha is a state district of Pernambuco. Both are marked inapplicable for a separate municipal government. Boa Esperança do Norte appears as an ordinary municipality of MT. The report separately records 26 states and the DF. [IBGE classifications and source verification](c11-ibge-geography-verification.md)

### Institution types and evidence states

The export groups observed records by institution type and gives each named seed or roster member its provider and source. For example, the directories contain **19 company memberships**, of which 15 are in MG and four in BH. All 19 remain publisher candidates. The BH source combines companies and autarquias in one group, leaving the company subtype unresolved for five additional members. A company can also count as an indirect employer.

| State | Observed example and scope |
|---|---|
| Verified | SMFA and CMBH each have an issuer-specific DOM act and exact page. |
| Candidate | The Prefeitura website-owner seed and the observed companies await their own publisher proof. |
| Missing | The Prefeitura institution and Câmara are absent as rows from the reviewed BH executive listing. The Câmara has separate first-party and publication proof. |
| Inapplicable | Municipal judiciary is structurally inapplicable in an ordinary municipality. Courts of another level can exercise jurisdiction there. |
| Unknown inventory | Total employers in BH and across Brazil remain unknown. The BH executive directory leaves accounts-court oversight unassessed. |

## Pilot qualification

| Cohort | Current primary directory rows | Known provider keys in scoped cohorts | Verified issuer acts / configured | Exact issue pages / configured | Qualified event checks / configured |
|---|---:|---:|---:|---:|---:|
| Federal ownership, workplace must be evidenced in MG or DF | 6 | 8 | 1 / 1 | 1 / 1 | 2 / 2 |
| MG state institutions | 96 | 96 | 0 / 0 | 0 / 0 | 0 / 0 |
| BH municipal institutions | 48 | 49 | 2 / 2 | 2 / 2 | 0 / 0 |

The three mixed-ownership Interlegis examples remain in the national inventory. Federal primary counts include the two federal seeds and the six CNJ profiles. TRF6's MG jurisdiction cannot assign a vacancy workplace or turn a federal court into a state employer. Three state-owned seeds have no independently matched pilot jurisdiction and remain unassigned. BH includes the CMBH seed and two municipal seeds sharing exact roster IDs. Its branding candidate remains separately visible. MG has **no configured publisher or exact-page qualification**. Its frozen publication root returned a client shell. The observed state roster alone cannot qualify a reader. [Pilot selection rules](../../../rebuild/inventory/pilot.json) · [Neutral source roots](../../specs/dentro-rebuild/fixtures/a1-pilot-roots.json)

- **Federal.** C2.1 qualifies TRF6 administrative publication in DOU on 31 July 2025, Section 3, page 212. C4.1 traces opening edital 1 of 10 October 2024 from the exact DOU opening page through the órgão and Cebraspe's event-specific route. The official API describes the historical event as closed. A one-day difference between the DOU and banca captions on homologation edital 14 remains unresolved. C4.2 qualifies one opening attachment among 24 listed using the reviewed script and public API. The initial HTML had zero anchors. JavaScript execution and browser rendering were not used. The two checks concern the same historical route and do not provide a count of eligible active concursos. The blocked DOU homepage observed at the A1 freeze remains a separate access observation. [Tribunal issuer/page](c21-database-integration.md) · [Event chain](c41-event-route.md) · [Script attachment](c42-javascript-attachment.md)
- **BH.** The DOM issue for 10 November 2026, edition 7803, page 55, supports CMBH's procurement notice. The 13 November issue, edition 7807, page 11, supports SMFA's concurso validity extension. SMFA is anchored by its current directory membership. CMBH has its own first-party seed and is absent from the executive directory. Prefeitura and the companies do not inherit these proofs. The DOM public date lookup, issue summary and PDF route worked for the retained issues. Protected act detail and edition-by-ID routes returned 401 at the documented check. [Municipal proof and limits](c22-shared-municipal-publisher.md)
- **MG state.** No reviewed publisher act, exact issue, event-specific route or continuous archive is currently qualified. The pilot includes the source-listed state executive, legislative, judicial, oversight, MP, defensoria and indirect families at their recorded classification strength. Employer eligibility and public hiring regime remain separate questions. [Scoped state directory](c13-directory-reconciliation.md)

The frozen blind interval remains **9–15 November 2026** in America/Sao_Paulo. The distinct initial search window runs from 16 November 2022 inclusive through 16 November 2026 exclusive. Each of the three cohorts has **0 of 1 completed blind-week windows** and **0 of 1 completed four-year windows**. Counts of eligible concursos, missed items, unrelated downloads and unrelated bytes are **unknown** for each cohort. There is no completed blind acquisition to compare with independent labels and no relevance audit of all its downloads. Exact dates, the sampled historical TRF6 material and the intentional CMBH procurement proof cannot supply these denominators retrospectively.

**C4 and phase C remain open.** The C4 parent still requires an observed authorization without a banca. C4.3 records one required example and zero qualified. Continuous pilot readers, defensible missed-item and download measurements, and independent acceptance remain pending. C3's cursor, overlap and replacement-route evidence consists of bounded local drills, including a retained official DOM response and simulated route moves. No pilot-wide live polling or publication-window completion follows from those tests. [C3.1](c31-complete-page-cursor.md) · [C3.2](c32-overlapping-dates.md) · [C3.3](c33-route-recovery.md)

## Reproduction and verification

The reporter used the existing isolated PostgreSQL 16 candidate, the iaia application role and image `sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7`. The CLI reads compact proof records in one read-only snapshot. It made zero publisher requests and loaded no PDF bodies or extracted page text. The runtime mounts the neutral source-root fixture and excludes the answer-key directory. This card introduced no database migration, package, deployed service, API or browser UI.

```sh
python3 -B -m rebuild.inventory.run verify --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b
set -o pipefail
python3 -B -m rebuild.inventory.run report --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b --page-size 200 | gzip -n > docs/verification/dentro-rebuild/evidence/c43-inventory/national-inventory.jsonl.gz
gzip -t docs/verification/dentro-rebuild/evidence/c43-inventory/national-inventory.jsonl.gz
```

The first command returned the following final lines. [Full test output](evidence/c43-inventory/tests.txt)

```text
Ran 15 tests in 3.766s

OK
```

The saved stream contains 1 summary, 4 directories, 11 seeds, 153 memberships, 3 publisher acts, 2 event checks, 5,603 territories and 1 end record. The CLI and gzip integrity check exited 0. Its compressed size is **118,302 bytes**, SHA-256 `9521c863b8355b46ca91d82aa8825475b93960deda91f79ad40c755d00308e8c`. The decoded file is 4,355,898 bytes, SHA-256 `f44efc58b8942a94a7753f5d9c36515699fb2b4d937743507173f10572977a17`. A new export records its actual transaction timestamp.

```json
{"levels": {"locality": 5571, "region": 5, "uf": 27}, "record": "end", "territories_emitted": 5603}
```

Regression tests exercised keyset pages of 43, 199 and 200, the two nonmunicipal localities, federal ownership and workplace handling, same-host issuer separation, and a configured three-act denominator. Real PostgreSQL fault tests withheld changed issuer/page/source evidence, later unresolved checks, revoked origin links, and changed policies. The initial stricter page-ID check exposed that migration 0022 kept the original municipal proof IDs when backfilling their source digests. A read-only query confirmed the earlier ID format for all four stored versions. The corrected reader verifies both ID forms and requires the same act-source match for each. Mutations in the tests are rolled back, with explicit keys for synthetic identity rows.

The parent reran the final test command and obtained `Ran 15 tests in 0.865s` and `OK`. A separate read-only SQL enumeration matched all 5,603 distinct IDs in the saved export. The parent compared row fingerprints and original container identities, states, start times and restart counts. Its local evidence directory is `/tmp/dentro-c43-parent`. The preserved comparison output follows. Separate Astra review and phase acceptance remain pending.

```text
Services: 73 compared; 0 changed; 0 additional containers.
vps: 11 existing tables and 26 original rows preserved. Added rows on existing tables: {}
New tables: {}
iaia: 31 existing tables and 6110 original rows preserved. Added rows on existing tables: {}
New tables: {}
```

**Strongest alternative considered.** A materialized national table could make repeated exports faster. It would need a second invalidation path for changed directory checks, superseded policies, revoked sources and exact-page proofs. Reading the existing authorities in one snapshot makes those changes visible on the next report and avoids a new migration. Geographic reads use the existing level/code index, and the export processes every page within the CLI's bounded runtime.
