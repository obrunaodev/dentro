# VPS owner work reservations

The VPS account service can reserve one typed refresh, history, or upload request
under the same account lock that checks the current session. Concurrent work from
one owner shares the same job, byte, and idempotency limits. Equivalent requests
reuse one opaque private handle. A shared public execution key omits the owner,
while private uploads remain isolated by their owner and generation.

Unused reservations expire on database time. Dispatch binds an exact immutable
ID, and dispatched work remains charged until its exact authenticated terminal
outcome can be reconciled. Rebinding a dispatch ID to another handle returns a
domain conflict. Completed upload bytes stay charged until the future erasure
path supplies proof. Failed or cancelled dispatches release their reservations.
Expiry and replay leave unrelated accounts and handles independent.

```text
Ran 14 tests in 26.545s

OK
```

The isolated PostgreSQL 16 proof includes actual concurrent connections for the
last job and byte slot, terminal outcomes, private handle reads, duplicate
requests, expiry, rollback, logout, and dispatch conflicts. The limits are
explicit test policy inputs, with production values still to be measured.

F still needs normal HTTP and outbox wiring, shared execution and backpressure
on iaia, and erasure/replay retention. An in-memory quota was considered. It
cannot serialize multiple VPS request processes or survive a restart with its
outstanding charges and receipt identities intact.
