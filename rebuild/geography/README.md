# C1.1 IBGE geography

This iaia-only command imports Brazil's macroregions, federative units and
municipality-level statistical localities from the official IBGE Localidades
API into PostgreSQL 16.
It has no API or browser interface, institution directory, government records,
VPS label replication or production deployment.
Analytical micro/meso/immediate/intermediate regions remain in captured source
evidence; they are not separately imported territories in this slice.

## Source and identity

[The official API documentation](https://servicodados.ibge.gov.br/api/docs/localidades)
describes `regioes`, `estados`, `municipios` and `view=nivelado`.
The importer captures the three nationwide listings, an independent flattened
national municipality listing and one flattened listing per source-provided UF.
It checks exact national/per-UF membership, duplicate IDs, names and all available
UF parent chains before opening a database connection.
Counts come from these responses, not a frozen list or hardcoded total.
Missing optional analytical hierarchy is allowed when independently corroborated
flat/per-UF records establish the locality's UF.
The live 2026-11-16 source includes Boa Esperança do Norte with `microrregiao=null`.

Identity is `ibge:<API level>:<normalized numeric code>`.
For example `ibge:uf:53` and `ibge:locality:5300108` represent two IBGE statistical
levels; their overlap does not create a second government.
Names, legal classification and source ordering never form part of an ID.
The reviewed [classification metadata](classifications.json) records the narrow
Brazilian legal exceptions separately from identity and ordinary source data.
[IBGE's territorial areas definition](https://www.ibge.gov.br/geociencias/organizacao-do-territorio/estrutura-territorial/15761-areas-dos-municipios.html)
distinguishes municipalities, the Federal District and the State District of
Fernando de Noronha.
The UF is `federal_district`, its Brasília statistical locality is
`federal_district_locality`, and Fernando de Noronha is `state_district`.
No municipal government, judiciary, or DF administrative-region municipalities
are inferred from an endpoint named `municipios`.

## Run

Apply the iaia migration manifest first using the existing migration workflow.
Only append-only iaia migrations 0005–0007 belong to this slice.
Use an owner-only iaia application-role password file; the app database and its
credential are never mounted or contacted.

```sh
python3 rebuild/geography/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --capture-to /tmp/ibge-first.json
python3 rebuild/geography/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --capture-to /tmp/ibge-second.json
```

The host captures public HTTPS data because the existing database network is
intentionally internal.
A one-off, read-only container joins only that existing iaia network, with the
existing pinned dependency image, one application secret, a 384 MiB memory cap
and a two-minute execution timeout.
No network, image, dependency, running-service configuration or restart is needed.
The fresh capture subprocess has a 200-second wall limit and its fetch loop a
180-second deadline, a 12-second socket timeout, one retry, an 8 MiB response cap
and a 24 MiB combined capture cap.
Redirects are not followed; reads check the deadline between bounded chunks.
The importer has no pagination or unbounded retry loop.

Retain a capture with `--capture-to`; use a distinct new path for each fetch.
For explicit reproduction, replace it with `--snapshot /absolute/capture.json`.
A capture is immutable evidence/input, never a substitute database.
Its trusted operator may supply previously captured official bytes; SHA-256
detects accidental corruption and does not authenticate an arbitrary local file.

## Database behavior

`dentro_iaia_geography` holds one current row per IBGE level/code.
Its parent IDs reference other imported territory rows.
Names and classifications update in place, preserving the primary key and first
material provenance; only materially changed rows receive a new last snapshot.
`dentro_iaia_geography_snapshot` stores each distinct raw source cohort once,
including exact raw response bodies, official URLs, SHA-256 hashes, retrieval
dates, response validators, classification evidence and derived counts.
The digest identifies fetched bytes; the API supplies no authoritative release
date in these responses, so retrieval time is not presented as a release date.
No raw body is copied into territory rows.
`dentro_iaia_geography_check` records each successful invocation and retrieval
interval even when no territory changes and its snapshot was seen previously.

An iaia-only advisory lock serializes the short database transaction.
The complete provenance, all changed territories and successful check commit
together; SQL failure rolls them all back.
An incoming materially changed cohort must start after every accepted source
check ended; stale or overlapping changed captures fail closed and require a
fresh capture.
An unchanged older replay may record a check but cannot rewind facts.
Archived past captures remain valid; a source time more than 30 seconds in the
future or a mixed source interval over 192 seconds is rejected before SQL.
Source ordering, whitespace or classification-evidence-only changes create
provenance without rewriting unchanged territory rows.

A missing source member never deletes or silently retires an existing ID.
The entire sync is rejected for explicit future retirement reconciliation,
preserving references and the last accepted geography.
This slice does not implement retirement or pretend an omitted entity is active
under a new identity.

## Verification

```sh
python3 -B -m unittest discover -s rebuild/geography -p 'test_*.py' -v
python3 rebuild/geography/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --snapshot /tmp/ibge-second.json --verify
```

The real PostgreSQL suite checks retained rows, changed names/classification with
stable IDs, semantic reorder, metadata-only changes, stale/overlapping cohorts,
late SQL failure after an earlier successful write, malformed/duplicate input,
and consistently omitted existing geography.
All changed-name/classification and failure probes roll back, preserving the
official imported data and every preexisting public table/fixture.
Identity-sequence gaps from rolled-back check receipts are normal PostgreSQL
behavior and do not represent accepted checks.

The strongest simpler alternative was one national flattened official API listing
with stable IBGE-code IDs.
It was rejected because a valid-JSON omission or inconsistent parent would lack
the independent nested/national/per-UF membership checks used here.
