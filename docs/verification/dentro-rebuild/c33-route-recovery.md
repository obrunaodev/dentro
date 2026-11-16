# C3.3 independently verified route replacement — author verification

Implemented locally in the backend/CLI only; no browser interface, deployment or actual official URL move is claimed. The [module guide](../../../rebuild/listings/README.md#independently-verified-route-replacement-c33) explains the explicit trusted configuration boundary, supported proof and reader protocols, effective scope, historical aliases and revocation behavior. Independent acceptance remains pending.

Additive migrations 0027 and 0028 add a source/listing route head with retained history, and an optional scan generation binding. Existing no-route C3.1/C3.2 identities and behavior remain unchanged. The existing content-addressed institution source-document table retains exact independently fetched authority and replacement bytes; route history references their SHA-256 values instead of duplicating raw bodies. Firstparty authority is an explicit operator-reviewed source/listing configuration, never inferred from a domain or supplied by the candidate. That configuration is immutable after registration. The exact authority anchor must name the configured institutional scope and link each candidate URL. Verification and archive dates must fit the declared effective interval. Every candidate body must pass a supported complete reader, and authority self-proof is rejected.

Network calls and parsing occur outside SQL transactions. Activation locks the route, compares its generation, archives proof and appends history atomically. Page commits acquire the same route lock before their scan lock, fencing old workers and unbound input-file bypass after replacement or revocation. Immediately repeated identical activation acknowledges the prior generation without duplicating history. Fresh observation metadata over the same verified route creates a distinct scan while reusing durable editions. Changing exact URLs or reader protocol requires another authority verification. Old route inputs, original pages and every historical proof remain accessible in PostgreSQL; no automatic redirect following or mutable edition identity is introduced.

Regression tests use the existing isolated PostgreSQL runtime and mock HTTP at the source-fetch boundary. The moved-route fixture is entirely synthetic: `authority.example.org` explicitly links `new.example.org`; it does not claim any observed official migration. Tests require both that link and a reparsed replacement body; malformed JSON, wrong item dates, unsupported adapters, IP/private-style routes, missing/incorrect scope links and out-of-period verification are rejected. Tests retain the old scan URL and authority raw bytes, keep one durable edition across old/new routes and a fresh unchanged observation, verify replay, source isolation, and block old scan commits after revocation. An interrupted replacement fetch leaves the original active. A PostgreSQL I/O-boundary interruption after the real UPDATE but before commit rolls back both route state and newly inserted evidence bytes. A proposal paused at HTTP while another connection revokes the route cannot reactivate it. Existing C3.1/C3.2 tests still cover complete-page rollback, concurrency, overlap, extra editions and actual retained DOM response parsing.

Observed commands/output:

```text
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
PASS: iaia migrations applied=2 total=28

sh rebuild/listings/check.sh
Ran 16 tests in 2.572s
OK

sh rebuild/listings/route-replay.sh --fresh
PASS: synthetic C3.3 normal CLI move/replay; generation=2 history=2 durable_versions=1

git diff --check -- rebuild/listings rebuild/migrations docs/verification/dentro-rebuild/c33-route-recovery.md
[exit 0; no output]
```

The normal CLI drill invokes `rebuild.listings.routes` for registration, status and repeated recovery, then `rebuild.listings.runner --active-route` on the same PostgreSQL instance. Explicit replay files replace only HTTP transport. The fixture remains in `c33-cli-fixture/moved`; only `--fresh` resets that named synthetic fixture. Unit probes delete only their own source/scan/version rows; content-addressed source evidence is retained. No existing service, GPU setting, SSH target, live database, dependency, historical migration or unrelated backend draft was changed. No worker commit was created.

Strongest alternative considered: treating a redirect, shared host or accepted JSON response as sufficient replacement evidence. Rejected because none establishes a scoped firstparty link or reader capability. Automatic candidate discovery, authority-policy changes, scheduling, extraction and C4 remain outside this card.
