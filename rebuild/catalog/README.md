# B2.1 isolated synthetic catalog candidate

The new Compose project `dentro-rebuild-b21-local` serves the normal catalog entry
at http://127.0.0.1:18123. B1.2 remains running unchanged at port 18122. This is a
local synthetic demonstration, not a production release or discovery result.
There is no account login, personalization, real official document, official URL,
analysis workspace or automatic collector in this candidate. Preferences remain
future work. Every card is explicitly labeled SYNTHETIC and without official validity.

## Normal delivery path

`synthetic.json` freezes one classified mock result, with opaque stable IDs and a
digest of the mock document description. Its `verified` reason means the synthetic
fixture passed wire validation; it does not assert official verification. No A1
answer key or discovery input is read. The publisher only accepts the classified
`SYNTHETIC` input class. A future official publisher needs independent provenance
validation and the E1/E3 domain schema gate; flat v1 facts are not a production
catalog domain model.

`publisher.py publish` commits result, source revision fingerprint, ordered lane
allocation and immutable outbox envelope in one iaia PostgreSQL transaction.
Identical source revision retry creates no second message; a changed revision
reuse or nonconsecutive new revision fails without allocating a sequence. The
separate `send` command reads one pending envelope and sends it to the VPS API.
The VPS commits the inbox, entity revision fingerprint, compact replacement and
cursor together. The HTTP ACK is constructed after the outer connection commits.
The sender verifies the authenticated ACK against the exact message, sequence,
receiver and entire envelope digest, then commits only that outbox acknowledgment.

Receiver replay returns the saved ACK; conflict/revision floors remain durable.
A detected transport or entity revision gap records a separate durable hold;
`/api/catalog` returns 503 while `blocked_through > cursor`. Delivering the full missing ordered transport range releases a transport hold.
An entity revision gap at the current sequence can require staged source
reconciliation; that staged recovery remains a later recovery gate. Manual cursor
jumps, record rewriting and clearing an unreconciled hold are not permitted. The B2.2 committed lost-response
drill is described below; B2.3 owns the live withdrawal/older-arrival drill. SQL regression
covers their foundations without claiming those future live drills are complete.

## Credentials, topology and local transport

API mounts only the existing VPS application password. Publisher mounts only the
iaia application password. Neither mounts an administrator credential. Each joins
its own existing B1.1 database network; publisher has no VPS database network.
Only the private internal transfer network connects the two application endpoints.
Web mounts no credential and publishes only loopback 18123. Its nginx returns
404 for `/transfer/`; only `/api/` is proxied to the API.

The transfer credential is an independently generated 256-bit random HMAC key in
an external mode-0600 file inside a mode-0700 directory, shared only by API and
publisher. Its exact configuration JSON is `{ "epoch": <positive integer>,
"key": <64 lowercase hex characters> }`. Never store it in the repository,
browser, image or request JSON. The receiver rereads this file on every use, so
replacement of its key or epoch invalidates previous assertions immediately.
Deployment must replace the mounted file consistently at both endpoints; this
candidate does not implement remote credential-distribution operations.

`auth.py` freezes the local binding: HMAC-SHA256 covers epoch, operation
`deliver|ack`, POST, exact `/transfer/v1/catalog`, `iaia-events`,
`catalog_revision`, issue/expiry instants and SHA-256 of exact raw body bytes,
separated by newlines. Operation derives the fixed service/audience pair
`iaia-transfer → vps-transfer` or its ACK reverse; client claims cannot choose
another identity. Headers are `X-Transfer-Issued`, `X-Transfer-Expires`,
`X-Transfer-Epoch` and `X-Transfer-Signature`. Sender assertions last 60 seconds;
receiver enforces `issued <= now < expires`, maximum 300 seconds and current epoch.
Authentication precedes inbox lookup. Signatures differ for delivery and ACK.

HTTP is confined to this isolated local Docker demonstration. HMAC provides
integrity/authentication, not transport confidentiality. The reviewed HTTPS
reachability/TLS boundary remains required before cross-host or real/private use.
Sender rejects redirects, ignores ambient proxies, and permits only the fixed API
endpoint. Requests and ACKs cap raw and canonical JSON at 65,536 bytes, use the
frozen v1 exact shape, and reject duplicates/nonidentity encodings. Request body
read has a five-second total deadline; sender network timeout is five seconds.
Connections, SQL statements and locks have fixed timeouts. No signed body or
credential is written to logs.

## Build, launch and commands

Use the existing frontend lockfile/modules, reviewed local Python runtime and
pinned nginx image; no package installation, image pull or new dependency occurs.
The build checks local image identity and direct installed package versions.
First apply the additive manifests with the existing per-side migration runner;
0001 is immutable. Each numbered migration contains exactly one SQL statement.

```sh
export VPS_APP_PASSWORD_FILE=/tmp/dentro-b11-review20261116-2/vps/app_password
export IAIA_APP_PASSWORD_FILE=/tmp/dentro-b11-review20261116-2/iaia/app_password
export TRANSFER_TOKEN_FILE=/tmp/dentro-b21-20261116/transfer_credential
python3 rebuild/migrations/run.py --namespace app --password-file "$VPS_APP_PASSWORD_FILE"
python3 rebuild/migrations/run.py --namespace iaia --password-file "$IAIA_APP_PASSWORD_FILE"
NODE_BINARY=/Users/bruno/.nvm/versions/node/v24.21.0/bin/node python3 rebuild/catalog/build.py
docker compose -f rebuild/catalog/compose.yaml up -d --no-build --pull never
docker compose -f rebuild/catalog/compose.yaml run --rm --no-deps publisher python publisher.py publish
docker compose -f rebuild/catalog/compose.yaml run --rm --no-deps publisher python publisher.py send
```

The external paths above identify this retained candidate; they are not secret
values. A new candidate needs independently generated external configuration.
Commands are explicit bounded invocations, not a retry daemon or scheduled job.
No existing application/database container needs a restart.

## Browser API and verification

`GET /api/catalog` defaults to 30 items, permits 1–100 and accepts only a bounded
opaque `after` contest ID. Unknown/repeated query keys fail with 400. SQL applies
`state='current' AND contest_id > after ORDER BY contest_id LIMIT limit+1` using
the `(state,contest_id)` index, with the unique contest ID as the tie-breaker.
Response contains `items`, nullable `next_cursor`, `limit`, `fixture_only`;
items include snapshot, synchronization time and explicit demonstration label.
This cursor is a position, not an authorization token. Public synthetic catalog
read is unauthenticated; F1 owns candidate authentication. Frontend uses the
same-origin API, five-second fetch deadline and explicit Load more pagination.
Withdrawal removes current cards without discarding revision fingerprints.

```sh
PYTHONPATH=rebuild/catalog python3 -B -m unittest discover -s rebuild/catalog -p test_wire.py -v
docker compose -f rebuild/catalog/compose.yaml exec -T api python test_sql.py --side vps
docker compose -f rebuild/catalog/compose.yaml run --rm --no-deps publisher python test_sql.py --side iaia
```

`wire.py` adapts only frozen A2.2 wire/schema/authorization validators, excluding
the reference state-machine evaluator. Compatibility tests compare exact schema
registers, canonical bytes, valid fixture acceptance and invalid input rejection
against the unchanged frozen module. Authentication tests exercise real HMAC
bytes, operation separation and current-file epoch/key replacement.

SQL tests use the actual narrow PostgreSQL role and real production statements,
with a unique synthetic contest inside an outer transaction deliberately rolled
back. Nested savepoints verify atomic failure, idempotence, conflicts, gaps and
withdrawal floors. They do not prove durable crash recovery or a committed replay
drill; the normal separate-process publish/send path proves the B2.1 committed
pipeline. Tests preserve existing rows and require neither temporary-table nor
schema privileges. There is no database fallback or mocked SQL engine.

Strongest alternative considered: add a richer browser-specific catalog envelope.
The unchanged strict v1 projection already expresses this explicit synthetic
fixture; deferring domain expansion preserves compatibility and avoids inventing
real institutions, publication proof, offering scope or source URLs.

## B2.2 committed response-loss replay

`replay_drill.sh` appends the next revision of the same retained synthetic contest,
keeping its facts and evidence unchanged and advancing its source-check time by
one second. It refuses to prepare while any outbox message is pending. Every run
retains earlier revisions and ACKs; it adds one source result, outbox, inbox and
revision fingerprint while keeping exactly one current catalog card. Run it only
against this isolated retained local candidate, with the three external credential
paths above exported, and give it a new evidence directory:

```sh
sh rebuild/catalog/replay_drill.sh /tmp/dentro-b22-new-run
python3 rebuild/catalog/verify_replay.py /tmp/dentro-b22-new-run
```

The sender's keyword-only `lose_response=True` seam closes the actual HTTP
response after receiving its status and headers, before reading any ACK body or
opening the sender ACK transaction. It raises the explicit diagnostic
`Injected lost response after receiver HTTP status`. The existing API returns
that status only after the PostgreSQL commit. No HTTP fault endpoint, credential
change, ACK reset or server restart is involved; ordinary `send` defaults to its
original behavior. This is loss at the sender response boundary, not a process
crash, host power loss or database-restore test.

The runner starts a fresh restricted-role sender container for every step and
mounts this source read-only over the existing candidate image. The unchanged
running API supplies receiver code and configuration. Newly opened database
sessions show the receiver's saved receipt and cursor while the sender is still
pending. The next sender process signs the same immutable stored envelope afresh,
validates the returned saved ACK and commits that exact ACK. Snapshot code
recomputes every stored envelope digest before emitting metadata; envelope and
projection bodies, keys and signed headers are never printed. Projection payload
digests, receipt IDs, commit IDs, synchronization times and original ACK times
permit equality checks without logging the signed body.

Before retry, the runner sends the duplicate with a wrong signature and with an
authentic but expired assertion. Both must return sanitized HTTP 409. The verifier
requires identical complete receiver metadata across these probes and replay,
including projection payload digest, saved ACK, revision rows, cursor and times.
It also requires unchanged original sender rows and a formerly pending new row
whose final ACK equals the receiver receipt. There are two delivery attempts and
two deliberately unauthorized probes; no background retry loop is installed.

Focused regression checks use only database/HTTP I/O mocks; authentication uses
real signing with a temporary private test credential. The committed drill, not
those mocks, provides the real HTTP/PostgreSQL evidence:

```sh
docker compose -f rebuild/catalog/compose.yaml run --rm --no-deps \
  -v "$PWD:/work:ro" --workdir /work/rebuild/catalog \
  -e PYTHONPATH=/work/rebuild/catalog publisher \
  python -B -m unittest test_replay test_wire -v
```

Strongest alternative considered: a transient forwarding proxy that consumes the
upstream ACK and drops the downstream connection. The explicit sender seam proves
the same committed/pending boundary without extra routing, another service or API
changes. Cross-host networking and abrupt process-crash recovery remain later
qualification gates.
