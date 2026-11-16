# C1.3 · Reconcile institutional directories

The operator can refresh one directory and ask which institution types it lists, which expected types are missing, and which questions that directory cannot answer. Results live in the isolated iaia PostgreSQL candidate and are available through the [directory command](../../../rebuild/institutions/directories.py). There is no browser control for this card.

## What the official directories showed

| Reviewed source and boundary | Observed rows | What the result establishes |
| --- | ---: | --- |
| [CNJ court directory](https://www.cnj.jus.br/poder-judiciario/tribunais/), federal regional courts section | 6 | The six court profiles listed under that heading. A court's territorial annotation does not establish where a job will be based. |
| [Senate Interlegis guide](https://www12.senado.leg.br/interlegis/produtos/o-legislativo-na-internet), named examples of institutional domains | 3 | Two legislative houses and TCU appear as examples. The guide permits examples from several government levels. These three happened to be federal. |
| [Minas Gerais government structure](https://www.mg.gov.br/estrutura-governamental), grouped institution records | 96 in 12 groups | ALMG and TCE-MG have distinct types under the same heading. The directory also lists 15 state companies, 17 autarquias and 12 foundations. |
| [Belo Horizonte government structure](https://prefeitura.pbh.gov.br/estrutura-de-governo), main executive directory panels | 48 in 6 groups | The report separates offices, executive units and indirect bodies. City council membership is missing from this executive listing. The Câmara has separate first-party seed evidence. |

The unit counted is a **membership in a specified part of a source**. A named office, a court, a company and an example URL have different meanings. No unique-employer count or national completeness percentage has been derived from adding these rows.

In Belo Horizonte the site owner's logo is candidate evidence for Prefeitura. The row for *Prefeito* describes an office. Neither substitutes for an institutional Prefeitura row. Municipal judiciary is structurally inapplicable, while the executive listing leaves accounts-court oversight unassessed. [C1.2 seed provenance](c12-institution-seeds-verification.md) · [Constituição Federal, art. 92](https://www2.camara.leg.br/legin/fed/consti/1988/constituicao-1988-5-outubro-1988-322142-normaatualizada-pl.html)

## Why memberships have their own identity

Overwriting a single institutional record from each new directory would lose disagreements between providers. Instead, each scope keeps its observation time, source URL, exact response digest, interpretation policy and membership history. Provider-native identifiers retain their scope. A verified link can connect a membership to a previously seeded institution. Similar names, shared domains or a repeated entry in a navigation bar supply insufficient evidence. The C1.2 importer can still run independently.

Byte-identical documents reuse the shared content store. Repeated observations can have distinct check receipts without rewriting unchanged memberships. A material policy or roster change retains a full version of that scoped membership list. This trades some storage on real changes for preserving exactly which rules produced the result.

The operator report distinguishes an institution type absent from a parsed listing, an uninspected family, an inapplicable family and an unresolved check. For instance, BH labels nine rows together as *Empresas e Autarquias*. Four names establish a company type. For the other five rows, the source leaves the subtype unresolved. This uncertainty remains visible even when other companies are identified.

## Reproducible evidence

The first four actual refreshes ran against preliminary policies. Tightening URI and classification rules retained another policy revision for each scope. An independent fresh enumeration using a separate HTML parser matched each of the 153 names and target URLs. Each row below is a fresh repeat of its accepted policy. BH and CNJ page bytes changed between checks, with stable membership. After review, the Senate guide was explicitly scoped as mixed-government examples and fetched twice again. Check 58 retained that policy revision and check 59 confirmed stable membership.

| Scope | Check ID | Exact response SHA-256 | Material revision SHA-256 | Memberships changed |
| --- | ---: | --- | --- | ---: |
| `bh-structure` | 48 | `3885fac4c59aa269a336cb96c43a33980ebd2f2fa7e815a968226068cd6ec03a` | `48f47b8811fa8ef5646dffed845bfabcc62a74601183f3a114616515cbe91fcf` | 0 |
| `mg-structure` | 49 | `4a1f4ff72f7bcae78f0d018b3f09c0c06cabd8f8b83b1a45650d882947f60cef` | `817ea58a4dba2adee86c3bfb5adb5f921d20e42d72a56f0b10a9b7b7f55583d4` | 0 |
| `interlegis-federal-examples` | 59 | `4890aa80f55bc5d856c276e6709e14947447fc0a5bc100951df0c7f63ec7d2fa` | `e69641a5f8685494b4433d72672382f879d729f7040723c466da0bf91facaf37` | 0 |
| `cnj-federal-regional-courts` | 51 | `f423826bd14ff649d6ce724a2bafdc63e2a39d3a9943bbe76bee597fa0744aac` | `04a7bcbef84767991b403b42cc639d3839245991f7608ff55e1f2d4fa049fe28` | 0 |

The six CNJ directory links use profile URLs. The reviewer independently fetched those profiles and checked their names and numeric WordPress identifiers. For TRF6 the profile ID is 193802, already identified in C1.2. The report links that seed through the same origin and profile URL while preserving both representations. Two BH entries, Prodabel and SUMOB, match earlier seeds directly by provider and native URL.

## Independent acceptance and preservation · 16 November 2026

Astra Ultra implemented the card and a separate Astra Ultra reviewer accepted the final code/data/migration manifest, SHA-256 `fda73aa6f07c9908bb5e8029dd84a60c74955be6d9fda757697319e77ebd7e37`. The manifest covers the ten new non-documentation files under `rebuild/institutions` and four appended iaia SQL migrations. The [operator guide](../../../rebuild/institutions/DIRECTORIES.md) includes the refresh, report, history and regression commands.

- Parent unit run on the final files returned `Ran 28 tests in 0.131s` and `OK`. The reviewer independently passed all 28 tests, two migration-manifest tests and the real PostgreSQL rollback drills. The normal C1.2 verifier also passed with the directory data present.
- Regressions exercised provider refreshes in different orders, stable identity through renaming, disappearing and returning rows, revision reuse, changed scope rules, bounded omission output and a database failure after writing the body and rows. The final PostgreSQL check returned `PASS: rollback-only probes leave every public table row version unchanged`.
- The independent reviewer stalled a real capture child until the outer deadline killed it at 45.04 seconds. A rollback-only database probe retained the prior 96 rows as last-known evidence and showed the new failure as unresolved. Two success replays tied with a failure on retrieval time left the failure visible. A later fresh check restored observed status. The actual four official scopes all finished observed.
- The isolated database retained 14 official checks and nine material revisions across the four scopes. The 309 stored member-version rows include the preliminary policies and their successors. The latest four lists contain 153 entries. Eight distinct response digests are referenced, seven of which added new byte bodies to the existing content store.
- All 5,684 original rows in 17 iaia tables and all 26 original rows in 11 VPS tables matched their pre-run fingerprints. The four migrations added three tables and one index to the isolated iaia database. Reapplying the complete manifest twice returned `PASS: iaia migrations applied=0 total=15` both times.
- All 73 pre-existing local containers retained their IDs, states, start times and restart counts. All 18 pre-existing draft files matched their original hashes. The artifact is a local CLI and PostgreSQL capability. Actual server deployment, browser integration, publisher qualification and wider coverage are outside this acceptance.

The reported gaps belong to the registry operator. A changed page or unresolved category can be inspected against the retained body, its scope policy and its latest successful revision. The operator can refresh that directory independently. The next delivery card, C2.1, checks publication authority separately.
