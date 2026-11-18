# E3 official catalog receiver on the VPS

The private `POST /transfer/v2/catalog` endpoint accepts bounded official catalog packets on versions `2.0.0` and `2.1.0` when `ENABLE_OFFICIAL_CATALOG_TRANSFER=1`. It requires that exact raw path and an empty query string. The isolation trial enabled it inside the catalog container using loopback HTTP. The default runtime keeps the v2 route disabled and the web proxy blocks `/transfer/`. There is no official browser, matching or selection endpoint in this delivery. [VPS API](../../../rebuild/catalog/api.py) · [Web proxy](../../../rebuild/catalog/web/nginx.conf)

## Receipt and ordering

V1 and v2 use the same `iaia-events` cursor, gap watermark and PostgreSQL inbox. The signed request is verified before the receiver can read a saved receipt. An exact replay returns the original canonical receipt even after subsequent messages commit. The official ACK uses the original version and identifies the original message, receiver, stream, sequence and canonical envelope digest. V1 and 2.0 keep their existing signature bytes and receipt schemas. [Shared commit](../../../rebuild/catalog/receiver.py) · [Authentication](../../../rebuild/catalog/auth.py)

The v2 HMAC-SHA256 input has the following ASCII lines joined by newline with no final newline. The operation is `deliver` for requests and `ack` for responses. The `original` argument to `auth.headers` is the request envelope in both directions. `auth.verify_official_ack` validates the signed response against the sender's original.

```text
credential epoch
operation
POST
/transfer/v2/catalog
iaia-events
catalog_revision
exact schema version from the original envelope
issued time
expiry time
SHA-256 of raw request or ACK bytes
SHA-256 of the canonical original request envelope
```

## Official history and withdrawal

The revision table keeps each accepted official payload, its digest and the originating saved inbox message. Revisions must be contiguous per contest. The projection binds each stable offering to its contest and act and points to the latest historical reference and any applicable withdrawal. A withdrawal targeting one offering requires the exact existing contest, act and offering. A contest withdrawal requires one of that contest's known acts and covers its official offerings, including first references received later. A higher historical reference can update the cited evidence while the applicable withdrawal remains in force. A reference alone provides no reopening or selection authority. [Official receiver](../../../rebuild/catalog/official_receiver.py) · [Revision migration](../../../rebuild/migrations/app/0014_official_catalog_revision.sql) · [Projection migration](../../../rebuild/migrations/app/0015_official_catalog_projection.sql)

A delayed matching revision consumes its transport sequence with a `stale` receipt and preserves the projection. A conflicting revision, an unbound withdrawal or an attempted offering rebind receives no receipt. Aliases, merges and splits require durable identity reconciliation and fail before receipt or cursor advancement. The reference view stores `historical_reference`, `verification_pending` and `selection_eligible=false`. The existing `/api/catalog` reads its separate v1 demonstration table. [V2 payload](e3b-official-catalog-wire.md)

Official delivery takes the shared event lane lock and then the transaction-scoped contest lock. The contest lock is available to a future selection transaction through `lock_official_contest`. A caller holding the contest lock must avoid taking the event lane lock. Actual owner admission and current lifecycle decisions remain open. [Selection and closure design](../../specs/dentro-rebuild/selection-retention.md)

## Isolated verification

The catalog image built using `rebuild/catalog/Dockerfile` and loaded the v2 codec from its flat `/opt/catalog` directory. A fresh PostgreSQL candidate reported `postgres (PostgreSQL) 16.16` and had no host port. The migration runner printed `PASS: app migrations applied=15 total=15` on installation and `PASS: app migrations applied=0 total=15` on replay.

The suite ran from the catalog image with `PYTHONPATH=/opt/catalog:/repo/rebuild/migrations`, the repository mounted read-only at `/repo` and `DENTRO_CATALOG_TEST_RUNTIME=/opt/catalog`. It printed `Ran 25 tests in 18.942s` and `OK`.

```sh
python -B -m unittest rebuild.catalog.test_official_receiver rebuild.catalog.test_official_wire \
  rebuild.catalog.test_wire rebuild.catalog.test_replay rebuild.migrations.test_migrations -v
```

The real HTTP tests cover shared v1/v2 ordering, wrong version and raw routes with valid signatures, reused message identities, loss and replay of a committed ACK, gap reconciliation, unsupported identity corrections and the withdrawal floor. PostgreSQL checks cover precommit rollback and exact contest lock contention. The separate `python -B test_sql.py --side vps` command printed `PASS: actual PostgreSQL receiver savepoint rollback, saved ACK replay, conflict/gap rejection and stale withdrawal floor` and `PASS: unique test fixtures rolled back; persistent candidate fixtures unchanged`. [Runtime tests](../../../rebuild/catalog/test_official_receiver.py)

A second version-specific sequence was the strongest alternative. It would isolate catalog delivery gaps but lose the ordering relationship with the existing v1 events. The receiver keeps one ordered sequence and separates the projection data by schema version.

## Opening act ownership

Each reviewed opening act UUID is bound to one contest in `dentro_app_official_opening_act`. Offerings in that contest can share the opening. The reference transaction checks the binding before updating its projection, and the projection's composite foreign key enforces the same relationship in PostgreSQL. A cross-contest attempt leaves the history, projection, cursor and inbox unchanged. The binding belongs to the typed opening reference, so a future shared authorization act needs its own scope rules. [Receiver](../../../rebuild/catalog/official_receiver.py) · [Opening table](../../../rebuild/migrations/app/0016_official_opening_act.sql) · [Backfill](../../../rebuild/migrations/app/0017_official_opening_act_backfill.sql) · [Foreign key](../../../rebuild/migrations/app/0018_official_opening_act_projection.sql)

The isolated version-15 candidate supplied a withdrawn offering for a migration fault test. The pre-fix receiver accepted that opening in a different contest with a fresh offering UUID inside a rollback-only transaction. The upgrade rejected the duplicate key and rolled back its entire batch. The test compared every old table and ledger entry before and after the migration failure. Rolling back the outer transaction restored the original snapshot and removed the injected receipt. The normal migration command then applied versions 16–18 to the retained candidate and replayed with no changes.

```text
PASS: conflicting retained opening binding rejected and the entire migration batch rolled back
PASS: the transient pre-fix conflict and its receipt rolled back to the exact v15 snapshot
PASS: app migrations applied=3 total=18
PASS: v15 rows and ledger entries preserved; 30 opening bindings recovered, including 9 withdrawn offering rows
PASS: app migrations applied=0 total=18
```

The signed HTTP regression accepted two offerings for one opening in the same contest and rejected a fresh offering for that opening in another contest. It also checked that PostgreSQL rejects a direct cross-contest reassignment. The completed runtime rerun printed `Ran 26 tests in 18.492s` and `OK`. The first run passed the new regression, then hit Uvicorn startup and PostgreSQL connection timeouts in other tests. The rerun used the same image and command. The v1 SQL drill passed on version 18. [Runtime tests](../../../rebuild/catalog/test_official_receiver.py)

An application-only ownership check was the strongest alternative. It could reject the conflict through the receipt endpoint but would leave direct writes able to create inconsistent projections. The composite foreign key makes the opening binding a database invariant.

## Authority-hold withdrawal

Version `2.1.0` suppresses one offering after a review or route authority hold. In the existing lane-then-contest transaction, the VPS checks the exact prior revision, contest, act and offering against the projection and stored revision digest. It verifies the prior source, source-check time and exact allowed citation before committing the withdrawal, history, receipt and cursor. The retained reference continues to identify the DOU source. Later `2.0.0` historical references cannot clear this withdrawal. [Authority packet](e3-authority-withdrawal-verification.md) · [Receiver](../../../rebuild/catalog/official_receiver.py)

The built sender passed the original Iaia sequence-1 reference and sequence-2 authority hold to a fresh app-schema-18 PostgreSQL VPS over loopback HTTP on a candidate-only internal Docker network. The client verified both canonical envelope SHA-256 values before sending and discarded the first hold response after the HTTP status. The saved receipt replayed exactly. [Sender transport](e3-official-transfer-drill.md)

```text
PASS: unchanged Iaia reference committed through the 2.0 transport
PASS: unchanged Iaia authority hold suppressed one offering and replayed its exact 2.1 receipt
PASS: prior 2.0 receipt, DOU source, and exact recalled role citation remained intact
```

The catalog image suite printed `Ran 40 tests in 75.497s` and `OK`. It exercised wrong prior keys, digests, source and citations, wrong version signatures and paths, atomic precommit rollback, stale replays, sibling isolation, and higher 2.0 historical references after an authority hold. The separate real PostgreSQL v1 SQL regression passed. [Receiver tests](../../../rebuild/catalog/test_official_receiver.py) · [Transport tests](../../../rebuild/catalog/test_catalog_delivery.py)

Reusing the 2.0 `source_withdrawn` reason was the strongest alternative. It would misstate the status of the retained PDF when only the review or acquisition route lost authority. The 2.1 receipt and history record that exact authority hold and preserve the historical source citation.
