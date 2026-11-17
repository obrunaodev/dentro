# E3 official catalog receiver on the VPS

The private `POST /transfer/v2/catalog` endpoint accepts a bounded official catalog packet when `ENABLE_OFFICIAL_CATALOG_TRANSFER=1`. It requires that exact raw path and an empty query string. The isolation trial enabled it inside the catalog container using loopback HTTP. The default runtime keeps the v2 route disabled and the web proxy blocks `/transfer/`. There is no official browser, matching or selection endpoint in this delivery. [VPS API](../../../rebuild/catalog/api.py) · [Web proxy](../../../rebuild/catalog/web/nginx.conf)

## Receipt and ordering

V1 and v2 use the same `iaia-events` cursor, gap watermark and PostgreSQL inbox. The signed request is verified before the receiver can read a saved receipt. An exact replay returns the original canonical receipt even after subsequent messages commit. The official ACK uses version `2.0.0` and identifies the original message, receiver, stream, sequence and canonical envelope digest. V1 keeps its existing signature bytes and receipt schema. [Shared commit](../../../rebuild/catalog/receiver.py) · [Authentication](../../../rebuild/catalog/auth.py)

The v2 HMAC-SHA256 input has the following ASCII lines joined by newline with no final newline. The operation is `deliver` for requests and `ack` for responses. The `original` argument to `auth.headers` is the request envelope in both directions. `auth.verify_official_ack` validates the signed response against the sender's original.

```text
credential epoch
operation
POST
/transfer/v2/catalog
iaia-events
catalog_revision
2.0.0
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
