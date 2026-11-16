# C1.2 traceable institutional seeds · 2026-11-16

**Accepted in local isolation.** Sol 6.1 Ultra implemented this card and a separate Sol 6.1 Ultra independently reviewed it. Work began at 15:44 BRT and finished within the 45-minute cap. No existing service was restarted, reconfigured or deployed.

## Imported records and evidence strength

The bounded bootstrap contains **10 unqualified institution seeds plus one website-owner candidate**, supported by nine official source documents:

| Provider/evidence | Records | Provenance |
|---|---|---|
| CNJ court directory and native profiles | TRF6, TJMG, TJDFT | Directory members |
| SIORG organizational record | Presidência da República, unit 26 | Structured registry record |
| CNMP directory | MPMG, MPDFT | Directory members |
| PBH government directory | Prodabel, SUMOB | Directory members |
| First-party institutional pages | Câmara BH, TCE-MG | Self-descriptions |
| Prefeitura BH website branding | Website-owner candidate | Branding only |

There are eight directory/registry records, two self-descriptions and one branding candidate. The Prefeitura logo does not establish a legal institution, directory membership or publisher authority. `dentro_iaia_institution.discovery_status` stores `unqualified_seed` for ten records and `site_owner_candidate` for the branding record. These are starting points for later registry verification; no record is a qualified publication source or proof of complete institutional coverage. This is CLI functionality with no browser interface, API endpoint or VPS consumer.

[The reviewed seed data](../../../rebuild/institutions/seeds.json) contains the exact source URLs, provider-authority basis, native identifiers, selectors and classification excerpts. Specific institutions and locations are data, not branches in importer code. No concurso identity, banca, career filter or hidden A1 answer key is an input.

## Identity and source proof

Each ID hashes the provider namespace and its native record identity. The imported sources supply CNJ numeric WordPress IDs, SIORG's organizational-unit URI, Câmara's Drupal node ID, TCE's CNPJ and complete provider-returned record URIs for CNMP/PBH. Names, acronyms or shared domains never cause a merge. A URI-based record whose route changes requires explicit later alias reconciliation.

Source-derived IDs are bound to the selected record rather than trusted from a declared seed value. CNJ profiles must also be linked by the actual court-directory anchor with the matching name. Known classifications require source evidence. Unknown government level, autonomy, administration or jurisdiction remains explicitly unknown/not asserted. MP is not assigned a fourth power or unsourced autonomy.

Territorial scope, government ownership and workplaces remain separate. TRF6's `directory_scope` records CNJ's MG category, not exclusive legal competence or job locations. Câmara's city reference is backed by its institutional statement. Other jurisdiction references remain null with `not_asserted`; null does not mean nationwide coverage. Real PostgreSQL tests verify that a state court can have city competence and that a DF body can reference DF's statistical locality without becoming municipal. Municipal judiciary and interpreting DF as a municipality are rejected.

TCE currently declares UTF-8 while supplying Windows-1252 bytes. The reviewed source configuration specifies that decoding explicitly; the untouched original bytes and hashes are retained. CNMP's provider-returned HTTP record URIs remain opaque identifiers; they are not fetched or silently rewritten as HTTPS destinations.

## Fetch, storage and transaction behavior

The host fetches only the reviewed source set. HTTPS validates certificates and hostnames, pins the connection to a resolved public IP, rejects private/link-local targets and does not follow redirects or use proxies. Content type/encoding, declared length, body hashes, HTML completeness, duplicate selected attributes and structural limits are checked. Limits include a 150-second capture deadline, ten-second socket operations, three MiB per response, 24 MiB per capture and a 170-second outer capture timeout.

A one-off worker uses the existing pinned Python image, existing iaia database network and only the iaia application credential. It has a read-only filesystem, 384 MiB memory limit and 120-second execution timeout. There is no database fallback, package install, image build/download or new network.

Append-only iaia migrations `0008`–`0011` add raw-document, snapshot, institution and successful-check tables. Previous migrations and geography code remain unchanged. Exact bytes are stored once per content hash; snapshot/check rows reference source metadata rather than copying whole pages into every institution. The final database contains:

- 11 current records: ten seeds and one site-owner candidate.
- 26 distinct raw document versions totaling 6333753 bytes across the retained checks.
- Five source/registry snapshots and five successful check receipts.

The nine logical source URLs can produce changing response bodies, so their distinct raw versions exceed nine. Identical bodies are deduplicated even across imports; the historical versions are not described as duplicate-free semantic content.

An advisory transaction lock protects the current rows and provenance. Changed records, raw evidence, snapshot and check receipt commit together. Failed SQL rolls back preceding writes. Material changes from stale or overlapping capture intervals are rejected; unchanged older replay cannot rewind facts. Missing managed bootstrap records are held for explicit withdrawal reconciliation, without deletion or retirement.

This command currently imports the **entire managed bootstrap cohort**. Its omission guard intentionally rejects partial-provider feeds. C1.3 must add source-scoped completeness and reconciliation before independent national/provider refreshes; this card does not claim that integration is already implemented.

## Actual runs and regression evidence

The initial normal import inserted eleven records, and its repeat changed zero. Stronger CNJ membership proofs then changed evidence metadata on three existing rows without changing their IDs. Both preliminary checks remain recorded. Against the final registry:

| Run | Inserted | Changed | Result |
|---|---:|---:|---|
| Final-registry first capture/import | 0 | 3 | Added the stronger membership evidence to existing records |
| Final-registry second capture/import | 0 | 0 | No material changes |
| Independent fresh capture/import | 0 | 0 | No row or identity changes |

The reviewer compared IDs, names, first/last material snapshots, `ctid` and `xmin`: the final fresh import performed no physical institution-row rewrites. Its source-cohort digest was `b19331221f10578c08fe0257bf76be46de775facd72b02c1d387acc28822adf3`.

Both implementer and reviewer passed real PostgreSQL tests for rename identity, stale/overlapping changes, same-name/same-host executive versus legislative records, geography foreign keys, DF distinctions, independent government/scope axes, omitted records and late injected SQL failure. Synthetic mutations roll back. All public-table rows remained intact across those probes. The reviewer also ran 29 independent normalization boundary checks.

Review identified and corrected insufficient scalar-ID binding, directory-name evidence without a matching link, ambiguous/truncated HTML, unsafe record URLs, coupled ownership/scope validation and JSON `false` comparing equal to numeric zero. The final JSON proof comparison checks both type and value. After that last pure-validation correction, all nine retained real source bodies still normalized to the same eleven records; no further HTTP import or database mutation was needed.

Parent's final unit output was:

```text
Ran 15 tests in 0.053s
OK
```

The existing migration-manifest tests separately returned `Ran 2 tests in 0.008s` / `OK` using the existing dependency image. No package was installed when host-only test execution lacked psycopg.

## Preservation and reproducibility

Parent independently verified all original rows in 11 VPS tables and 13 iaia tables, allowing only the four appended migration-ledger entries. Existing geography remains at 5603 records. All 73 pre-existing container IDs, running/stopped states, start times and restart counts remained unchanged. No remote server, GPU, private material, account or existing application configuration was changed.

Evidence and commands:

- [Institution instructions](../../../rebuild/institutions/README.md) — reviewed sources, fresh capture, replay and rollback-only PostgreSQL verification.
- `/tmp/dentro-c12-implementation-output.txt` — observed migration/import/test outputs, including preliminary and final runs.
- `/tmp/dentro-c12-capture-history.json` — exact capture file hashes and retrieval intervals.
- `/tmp/c12-final-first.json`, `/tmp/c12-final-second.json` — final-registry source captures.
- `/tmp/dentro-c12-independent-third.json` and `/tmp/dentro-c12-independent-review.json` — independent fresh input and final review.
- `/tmp/dentro-c12-baseline-20261116/`, `/tmp/dentro-c12-vps-final.json`, `/tmp/dentro-c12-iaia-final.json` — parent original-state fingerprints and final checks.

The reviewed twelve-file manifest SHA-256 is `60b8d5780c9139fc62e43ba86b017b3eaff1509d21a65f6f16e1a4816f8bc234`. It covers the eight files under `rebuild/institutions/` and four new iaia migrations. Sort full repository-relative paths and hash UTF-8 lines `<file SHA-256>  <path>\n`.

The strongest alternative was CNPJ-only cross-directory identity. It is useful for legal entities but cannot consistently identify court/legislative directory records or subordinate organizational units. Provider-native identities preserve those distinctions until reviewed alias reconciliation is available.

**C1.2 is complete in isolation.** Federal/state legislative directories, other independent bodies, indirect employers and broader national/pilot completeness remain C1.3 work. SIOM's inspected route was a JavaScript shell and direct PBH details returned 403; accessible directory evidence was retained without claiming those routes work. Diário/banca authority, reader capability, publication periods, workplaces and coverage remain C2–C4 gates. No production deployment or nationwide institution/source completeness is claimed.
