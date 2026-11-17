# E3 iaia official reference producer

`enqueue_official_reference` accepts the contest, opening proof and role proof IDs. It assembles the reference under the current iaia proof locks, then allocates a contest revision and shared event sequence. Migration 0076 records the revision and envelope in one row, with one copy of the full payload. The row indexes the typed offering association, opening and role proofs, route generation, scan and run, native policy, C2 qualification, origin and bound receipt. [Reference assembly verification](e3-official-reference-verification.md)

Two workers submitting the same current reference receive the original envelope, message ID, sequence and revision. Each replay verifies the saved envelope fingerprint and dependency binding. A stale proof fails before duplicate lookup. For an unseen receipt, the act and offering IDs must match the earlier revision and the persisted acquisition time must be strictly newer. A reviewed repair or policy requalification on the same acquisition remains pending until reconciliation can order those proof generations. The producer keeps the official reference historical and selection ineligible.

The strongest alternative was writing v2 envelopes to the existing v1 outbox. The existing sender reads that table as its v1 pending queue, so the isolated producer uses a dedicated v2 table and the same `iaia-events` counter. Sending from this mixed lane requires a unified reader that selects its next sequence across both tables. A later v1 sequence cannot be delivered across an earlier v2 gap. Dependency-driven invalidation, treatment of older data, delivery and deployment remain open.

## Isolated verification

- The PostgreSQL 16 clone `e3producer20261117` printed `PASS: iaia migrations applied=1 total=76`. Migration SHA-256 was `08ec84b98ae934afc309a3935c69baf5b50a819d04cd4f4d21999bc715c3b8cb`.
- The producer, reference and codec suite printed `Ran 17 tests in 51.912s` and `OK`. The v1 sender PostgreSQL checks also passed. Two concurrent duplicate calls committed one official event, and the actual v1 publisher committed the adjacent event. An injected failure after the counter update rolled back the revision, dependency bindings, envelope and sequence together.
- The retained TRF6 opening and Cargo 2 evidence produced official revision 1 at sequence 1. Replaying the exact proof tuple returned the same canonical bytes. The full-envelope SHA-256 was `942554b29235e7e547daf49c3f3bca8a4428ba984e01ef96d905fc17d9cf3c05`.
