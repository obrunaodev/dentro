# F4.4e VPS ingest authority primitive · 2026-11-18

The VPS answers a machine challenge about one existing private ingest command. The fixture uses a fixed loopback POST, exact canonical JSON, a ten-second challenge lifetime and separate HMAC credentials and signing domains for each direction. The request carries the complete command envelope. The decision binds its nonce, challenge digest, command ID, sequence, envelope digest and expiry. [Challenge and decision](../../../rebuild/accounts/ingest_authority.py)

Under the owner lock, the VPS compares the request with the saved envelope bytes, digest and sequence. It then checks the live owner revision, latest pending generation, dispatched reservation and bound quarantine digest and byte count. A revoked or disabled owner and a superseded generation yield signed denials for an exact saved command. An unknown or inconsistent command yields no signed decision. The VPS reloads the credentials and checks expiry after the authority lookup. [VPS authority](../../../rebuild/accounts/private_authority.py) · [Outbox verification](f44d-private-ingest-outbox.md)

The primitive ends at a signed point-in-time decision and exists only in backend code and the loopback fixture. The iaia ordered receiver, job transaction and processing gates remain pending. A future operation that touches bytes or publishes a result requires a fresh authority check at use.

## Isolated verification

The PostgreSQL 16 VPS candidate used an internal network with zero published host ports. The migration replay printed `PASS: app migrations applied=0 total=21`. The real loopback suite reported `Ran 4 tests in 12.613s` and `OK`. It verified the exact signed observation, challenge replay and expiry, owner revocation and erasure, generation supersession, credential rotation, and rejection of unknown commands and altered owner or sequence. The frozen transfer suite reported `Ran 23 tests in 0.401s` and `OK`. [PostgreSQL and loopback tests](../../../rebuild/accounts/test_ingest_authority.py)

The strongest alternative was a live lookup using the owner and object generation alone. Those identifiers cannot prove which exact durable command the owner queued.
