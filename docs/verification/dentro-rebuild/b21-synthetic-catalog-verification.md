# B2.1 synthetic concurso delivery · 2026-11-16

**Verified locally.** Sol Low implemented the [separate catalog candidate](../../../rebuild/catalog/README.md); Sol High independently verified its final source, actual PostgreSQL state, HTTP boundary and running images. Parent opened http://127.0.0.1:18123 in the browser and observed exactly one SYNTHETIC card, its simulated role/evidence, source-check time, synchronization time and revision 1. The existing shell at port 18122 remains available.

## Committed delivery

The mock input is the explicit `rebuild/catalog/synthetic.json` fixture. A generic synthetic-only publisher reads that file; it does not discover official data or consume A1 answer keys. Within the iaia database it commits the result, consecutive revision, sequence allocation and outgoing message together. A separate sender process sends the bounded immutable envelope to the authenticated VPS endpoint. VPS commits inbox, revision fingerprint, current projection and cursor together before returning an ACK. The sender authenticates and binds that ACK to its original message before recording completion locally.

Sol High queried both authorities from newly opened database sessions:

```text
message_id:      54ee102d-6e63-4b4e-8bb5-f147f0a76425
envelope_digest: b1b66dfa2a9b19b88567f5c7ad02be684e25f4a03188f9e23229531fd1007b57
iaia:            1 SYNTHETIC result, 1 acknowledged outbox, allocated=1
VPS:             1 inbox, 1 revision, 1 current projection, cursor=1, blocked_through=0
both databases:  fsync=on, synchronous_commit=on
```

The normal commands reported `SYNTHETIC result and outbox committed` and `Authenticated ACK committed`. The paginated browser endpoint returned one item for `limit=1`, with no next cursor. Querying after that ID returned an empty page. Source/evidence IDs identify mock content; the `verified` fixture reason means wire validation and confers no official validity.

## Boundaries and implementation

- Project `dentro-rebuild-b21-local` has a new API/web pair. Only web publishes loopback 18123. Nginx returns 404 for the transfer path. The internal sender has only iaia's app credential/network; API has only VPS's app credential/network. Web mounts no credential. Existing database and application services are untouched.
- The external transfer credential at `/tmp/dentro-b21-20261116/transfer_credential` is a private random 256-bit HMAC key with a current epoch. Request and ACK signatures bind operation, route, lane, kind, issue/expiry times and exact raw bytes. Issuer/audience context is derived after signature verification. The file is reloaded at use. No token values are stored in source, logs or browser assets.
- Runtime wire validation adapts the frozen v1 schema without importing its reference state machine. The frozen contract remains unchanged. Compatibility checks compare schema registers, canonical bytes and accepted/rejected fixtures.
- Raw and canonical envelopes cap at 65,536 bytes; only identity encoding is accepted. Request body read has a five-second total deadline. SQL, connection and lock budgets are fixed. Sender rejects redirects and ambient proxy use and bounds response reads. This internal local demonstration uses HTTP with message authentication; cross-host HTTPS and credential distribution remain deployment gates.
- Catalog reads use indexed keyset pagination with default 30, maximum 100 and a bounded unique-ID cursor. Invalid/repeated/unknown query parameters are rejected. Gap observations produce a durable hold and suppress current catalog responses while unresolved. Entity-gap reconciliation remains a later gate; the implementation never silently jumps cursors.
- Additive app migrations 0002–0006 and iaia migrations 0002–0004 install the isolated tables/index. Both applied 0001 files retain their hashes. Repeat migration runs returned `app migrations applied=0 total=6` and `iaia migrations applied=0 total=4`.

The strict flat v1 payload was retained over a richer browser-specific envelope because it suffices for this labelled synthetic sample. E1/E3 must qualify the actual official catalog domain and provenance before real publication. Publisher invocation remains explicit; no scheduled crawler or retry daemon was added.

## Verification and corrections

Independent final tests returned:

```text
Ran 3 tests in 0.007s
OK
PASS: actual PostgreSQL receiver savepoint rollback, saved ACK replay, conflict/gap rejection and stale withdrawal floor
PASS: actual PostgreSQL result/outbox/sequence rollback, transaction effects and idempotent publication; non-synthetic input denied
PASS: unique test fixtures rolled back; persistent candidate fixtures unchanged
```

The SQL regressions run real statements under the original restricted roles inside deliberately rolled-back outer transactions. They require no TEMP or CREATE SCHEMA privilege. They prove savepoint behavior and preserve durable fixtures; the normal separate-process delivery above establishes actual B2.1 commit evidence.

Fifteen independent HTTP boundary probes passed for authentication, lifetime, epoch, operation, schema, encoding and raw size. A 35,160-byte input expanding to 100,696 canonical bytes was rejected. Review found that Python rejected an excessive integer outside the expected parser exception class; runtime handling was corrected and a regression added. The final live API returned sanitized HTTP 409 for a 5,000-digit integer with unchanged inbox/cursor/hold. The historical frozen reference keeps its original bytes and parsing limitation.

Frontend failure handling now withholds old cards and distinguishes failure from a successful empty page. API startup validates its required transfer credential. These final changes were rebuilt and independently rechecked. Parent's final wire suite returned `Ran 3 tests in 0.006s`, followed by `OK`, and the normal API returned exactly one synthetic revision-1 item. All 47 pre-existing container identities, running states, start times and restart counts matched the baseline. No existing service was restarted.

## Final identities and scope

| Artifact | SHA-256 |
|---|---|
| API image | `4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7` |
| Web image | `0fb2e140633ad9d593076f2054143a39a28b4d62877ac876ba1d082a9de995ae` |
| Reviewed 30-file source manifest | `702f371ad286bd95a2315a4946822dcb172d4f3203b89aca8ccea455cae0d0f9` |

The manifest comprises the 22 tracked `rebuild/catalog` files plus the eight new SQL migrations. Sort those repository-relative paths lexicographically, construct one line `<file SHA-256>  <path>\n` per file, then hash their UTF-8 concatenation. Generated assets and dependency links are excluded.

B2.1 closes within the 45-minute cap. B2.2 still owns committed lost-response replay; B2.3 owns the live withdrawal/older-arrival drill. Actual host deployment, HTTPS, staged recovery, production provenance, account controls and object storage retain their later gates. Existing local dependency images were reused without package installation; lean images and capacity qualification remain pending.
