# C1.1 IBGE geography synchronization · 2026-11-16

**Verified in local isolation.** Sol 6.1 Ultra implemented the importer and a separate Sol 6.1 Ultra independently reviewed and reproduced it. Work began at 15:21 BRT and completed within the 45-minute cap. Only the isolated iaia PostgreSQL authority received new tables/data; no existing service was restarted or reconfigured.

## Imported scope and identifiers

The current official [IBGE Localidades API](https://servicodados.ibge.gov.br/api/docs/localidades) supplied:

| API level | Current records |
|---|---:|
| Macroregions | 5 |
| Federative units | 27 — 26 states and DF |
| Municipality-level statistical localities | 5571 |
| Total persisted geography rows | 5603 |

The locality total includes 5569 municipalities, Brasília's DF statistical record and the State District of Fernando de Noronha. These follow [IBGE's territorial classification](https://www.ibge.gov.br/geociencias/organizacao-do-territorio/estrutura-territorial/15761-areas-dos-municipios.html); the API endpoint's name does not turn every record into a municipal government.

| Persisted identity | Name | Kind | Parent |
|---|---|---|---|
| `ibge:uf:53` | Distrito Federal | `federal_district` | `ibge:region:5` |
| `ibge:locality:5300108` | Brasília | `federal_district_locality` | `ibge:uf:53` |
| `ibge:locality:2605459` | Fernando de Noronha | `state_district` | `ibge:uf:26` |
| `ibge:locality:5101837` | Boa Esperança do Norte | `municipality` | `ibge:uf:51` |

IDs depend on the IBGE API level and numeric code, independently of names, classifications and input ordering. DF's overlapping statistical levels do not create two governments. Narrow legal exceptions live in the sourced [classification data](../../../rebuild/geography/classifications.json), outside the importer logic. No government institutions or powers are generated from these geography records.

Boa Esperança do Norte has `microrregiao=null` in the current official response. Its valid modern hierarchy and independent flat/per-UF membership establish its UF. Optional legacy fields remain null in source evidence. Micro/meso/immediate/intermediate analytical regions are validated where relevant but remain raw provenance rather than separate persisted territory levels.

## Official acquisition and repeated runs

Each capture fetched **31 first-party responses**: regions, UFs, nested municipalities, flattened national municipalities and one flattened municipality listing for every source-provided UF. Exact membership and available parent chains are cross-checked before connecting to PostgreSQL. Counts come from the responses; the importer has no fixed 5571-record list or frozen national cardinality.

Acquisition rejects redirects, HTML, oversized bodies, duplicate JSON keys, malformed listings, inconsistent parents and mismatched provenance hashes. Reads check a monotonic deadline between bounded chunks. Limits are 180 seconds for capture, 12 seconds per socket operation, at most one network retry, 8 MiB per response and 24 MiB per capture, with a 200-second outer subprocess timeout. UTC retrieval dates more than 30 seconds in the future or a capture interval exceeding 192 seconds fail before SQL.

The first capture was saved through `source.py`, then imported through the normal runner's explicit `--snapshot` input. The second normal runner fetched its own fresh data. The reviewer independently performed a third fresh capture and normal import:

| Run | Inserted | Changed | Result |
|---|---:|---:|---|
| First import | 5603 | 5603 | Complete national geography inserted |
| Second fresh capture/import | 0 | 0 | IDs and material rows unchanged |
| Independent third fresh capture/import | 0 | 0 | Full row values and original row versions unchanged |

`changed` counts all inserted or materially updated rows, so the first run reports the same rows in both counters. Every run produced the same source-cohort digest:

`eaa9969f60563212ab59e822a6a74593c6fa9a5b7a207e915455635207cd39e0`

The independent before/after SHA-256 over complete geography rows plus PostgreSQL `xmin` was identical:

`e33c2b21a6a0032f2b498e221340086c55105f894fe267ec08f7dade1926066d`

All 5603 rows retained their first import transaction version. The database contains **one source snapshot and three successful-check receipts**. Raw response bodies are stored once per distinct source cohort, never copied into each territory row. Each check records its retrieval interval separately. Check identity-sequence gaps left by rolled-back tests are normal PostgreSQL behavior, not missing committed checks.

Retrieval times are acquisition evidence, not an invented IBGE release date. Saved JSON captures are immutable replay/evaluation inputs; PostgreSQL remains runtime authority. Their SHA-256 detects corruption and does not authenticate arbitrary operator-supplied local files. The official HTTP sources were successfully fetched from the host; the web-reading tool's separate 403 responses are not treated as an IBGE outage.

## Persistence and regression coverage

Append-only iaia migrations `0005`–`0007` create snapshot provenance, current geography and successful-check tables. Existing `0001`–`0004` and all app-authority migrations remain unchanged. Geography IDs have unique level/code constraints, explicit parent requirements and foreign keys. An iaia-only advisory lock serializes the transaction containing provenance, changed rows and the check receipt.

Unchanged data does not rewrite material rows, even if raw source ordering or classification-evidence metadata changes. Renames and classification corrections retain IDs and first material provenance. A materially changed capture must start after the latest accepted retrieval interval ends; older or overlapping changed cohorts are rejected atomically. An unchanged older replay may record a check without rewinding facts. An omitted existing territory rejects the entire sync; there is no implicit deletion or retirement.

Both implementer and reviewer ran real PostgreSQL regressions for stable IDs across rename/classification correction, source reordering, metadata-only changes, stale/overlapping captures, reference preservation, malformed/duplicate listings and consistently omitted existing IDs. A transaction-scoped trigger induced a late SQL failure after an earlier successful write; the entire transaction rolled back. These probes leave the official registry and existing fixtures intact.

The expanded migration verification now derives free temporary probe versions dynamically. Previously fixed `0002`/`0003` probe filenames would collide with later manifests and fail before exercising the intended SQL. Current verification uses free versions 8/9, genuinely testing pending-DDL rollback and transaction escape rejection. Two normal migration reruns returned `applied=0 total=7`; checksum, filename, gap, concurrency, missing-DSN and existing-reference checks also passed.

Parent's actual unit results were:

```text
Ran 9 tests in 0.015s
OK
Ran 2 tests in 0.007s
OK
```

The second suite covers the existing migration manifest rules. Real PostgreSQL regression results are additional to these unit counts. The independent reviewer also used a real HTTP boundary harness to verify redirect refusal, HTML rejection and the slow-response deadline.

Parent independently confirmed all original rows in **11 VPS tables** and **10 iaia tables** were preserved, allowing only the three new migration-ledger entries. All **73 pre-existing containers** retained their IDs, states, start times and restart counts. No administrator credential, other-authority secret, package installation, new image, network, GPU or remote server was used. Each database check mounted only that database's own application secret. The geography worker is limited to 384 MiB and one CPU.

## Evidence and reproduction

Follow the [geography instructions](../../../rebuild/geography/README.md) for migration, fresh capture, explicit replay and rollback-only PostgreSQL verification. This is CLI-only functionality, with no browser/API endpoint or VPS geography replication.

- `/tmp/dentro-c11-ibge-first-20261116.json` and `/tmp/dentro-c11-ibge-second-20261116.json` — complete official captures, each 8261825 bytes.
- `/tmp/dentro-c11-review-20261116/` — independent source hashes, third capture, row/xmin snapshots and review evidence.
- `/tmp/dentro-c11-baseline-20261116/` — original container states and per-authority row fingerprints.
- `/tmp/dentro-c11-vps-final.json` and `/tmp/dentro-c11-iaia-final.json` — parent preservation, count, kind and parent checks.

The reviewed twelve-file manifest SHA-256 is `58962c736a8842dc6e1cff097b7f0b11e88009a82620227c1eb82c72ba845e8e`. It covers all eight files under `rebuild/geography/`, the three new iaia SQL migrations and `rebuild/migrations/verify_runtime.py`. Sort full repository-relative paths and hash UTF-8 lines `<file SHA-256>  <path>\n`.

The strongest simpler alternative was one flattened official national listing with stable IBGE codes. It omits the separate nested/per-UF membership checks that detect valid-looking partial or inconsistent results, so the corroborated capture was selected. These are representations from the same provider, not proof against every possible upstream IBGE error.

**C1.1 is complete in isolation.** Institution directories, publication-source qualification, browser choices, VPS label-transfer contracts and production deployment remain outside this card. Geographic completeness does not establish nationwide concurso or Diário Oficial coverage.
