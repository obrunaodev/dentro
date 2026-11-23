# Nationwide source map bootstrap

The November 23, 2026 capture reconciles the current IBGE locality IDs with the existing Dentro source export. It creates one inventory row for each of the 5,571 statistical localities, including 5,569 ordinary municipalities and the two special locality records. It also inventories all 27 federative units and the federal scope.

| Measured item | Count |
| --- | ---: |
| Existing source records retained with a URL and provenance | 3,019 |
| Ordinary municipalities with a legacy Diário candidate | 2,514 |
| Official directory links for municipal institutions | 1,603 |
| Municipalities with one or more official directory links | 1,244 |
| Ordinary municipalities with neither a directory link from these captures nor a legacy Diário candidate | 2,154 |
| Scoped route records exported from the live verified history | 24 |
| Newly verified publishers | 0 |

The new directory links come from three official sources. The Paraná government supplied 546 links across 397 municipalities. ALESP supplied 623 São Paulo prefeitura links. The TCE-PI API supplied 434 Prefeitura and Câmara links across 224 municipalities. Names are matched within the UF and the TCE-PI rows are matched by IBGE code. The map retains the official directory URL and byte digest. Presence in a directory identifies a lead for the institution website. Publisher qualification still requires evidence that a particular Diário publishes for that institution.

The live history export contains 15 Diário and nine órgão route records across 15 scopes. These are existing history observations, with dates and evidence digests. The map retains legacy research candidates separately. Both sets are limited to the authority and scope represented by their original evidence.

The map is a seed inventory. It has no complete count of indirect employers and no nationwide banca directory, and it makes no claim about continuous coverage of archive dates. The municipal gaps are explicit. Ordinary municipalities carry their expected institution families, while Brasília and Fernando de Noronha use the existing special-locality classifications. No production import or scheduling change was made. All source collection and reconciliation for this export used official directory captures, deterministic processing and a read-only export from iaia.

## Reproduce the export

Extract `rebuild/inventory/national-coverage-inputs.tar.gz` into an empty directory and run:

```sh
python3 -B tools/build_national_coverage.py /path/to/captures \
  backend/reference_data/official_sources.json /path/to/national-coverage-map.json.gz
```

Two builds produced byte-identical output. Checks confirmed a unique row per IBGE locality, all 27 UFs, two special locality records, valid source references and SHA-256 fields on all 24 existing verified-route records.

## Shared publisher and organizer expansion

The expanded capture adds the [CIGA Diário entity directory](https://static.dom.sc.gov.br/?r=site%2Fpage&view=entidades). It maps 945 publisher-reported entities to all 295 Santa Catarina localities and preserves the 96 entries in the separate association and consortium sections with their native identifiers. It leaves the 96 entries unassigned to individual municipalities. This proves the publisher reports the relationships. It does not qualify a dated archive reader or establish exclusive legal publication authority. With this evidence included, 1,860 ordinary municipalities still have no mapped lead, down from 2,154 in the first capture.

The [nationwide banca seed list](../../../rebuild/inventory/national-organizer-seeds.json) records 16 distinct organizations. Eleven have exact official contest evidence. The other five are named in the Polícia Federal procurement market study, retained as discovery leads. Contact domains printed in the study carry no automatic website or contest qualification. An organizer assignment remains tied to its individual concurso and stated role scope. The national count of bancas remains unknown, so no completeness percentage is reported.

## Nationwide organizer research pass

The banca inventory now includes **43 organizer identities**. Forty-two have contest-specific public evidence, and IBAM remains a procurement lead. The 50 contest evidence records contain at least one example in every UF and the federal scope. Their geographic labels identify the specific procuring institution or contest, which can differ from an organizer's operating area.

Read the seed through `python3 -B -m rebuild.inventory.organizers`, or pass `--host www.vunesp.com.br` to match an exact organizer hostname. The reader keeps event links separate from general sites and retains access holds. These are research inputs to discovery. They carry no permission to fetch arbitrary URLs, activate a source, or apply a known banca to another concurso. The live crawler has no new automatic import from this artifact.

No national completeness percentage is available. The official records establish nationwide sampling and those individual assignments. Unidentified local organizers, historical name variants, in-house commissions and unobserved contracts remain open. Expansion can reconcile the official PNCP contract corpus with Diários, órgão editais and known banca event pages.

## Organizer discovery integration

The inventory contains 49 organizers with documented contest evidence. This pass added Consulpam, Tupy, FUCAP, Unicampo, Ágata and JCM from contracts or editais and verified the previous IBAM research lead against a signed-contract listing. Twelve organizer URLs are available as site or event leads.

The iaia scout reads the inventory for banca work. It recognizes exact event links and contest links already observed on an official root, and gives the model a name hint when a search result matches an exact inventory hostname. It keeps new organizers discoverable through the existing search. Directly seeding a queue with every organizer URL would sever the link to the contest being investigated. The official edital and referral verifier is still required before the worker records evidence.

Fifteen regressions passed in an isolated container on iaia. A live read from the official São Paulo page found SMGE2304 through the inventory-assisted path and retained a verified official edital digest through the existing 403 fallback. No production service or queue was changed.
