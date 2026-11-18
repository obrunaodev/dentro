# E3 shared iaia delivery outbox

`read_delivery_head` takes the shared event-lane lock and probes the same next sequence in the three outboxes. It requires one envelope of the expected version for that table and checks the stored message ID, sequence and canonical digest. A missing, duplicate, inconsistent, or corrupt head is held. The read releases the transaction before a transport attempt.

`commit_verified_ack` accepts a receipt from a trusted transport verifier. It independently checks the exact stored envelope binding, then commits the ACK and advances the contiguous floor together. An exact duplicate preserves the saved receipt and floor. A different stale or ahead-of-head receipt is held. Official reference and withdrawal ACKs are bounded, and v1 continues to use its original ACK columns.

`adopt_legacy_ack_prefix` checks at most 32 linked, existing v1 ACKs starting at the expected head. It stops at the first pending, official, or inconsistent event. An ACK ahead of the floor stays inert until preceding events are reconciled. The new floor starts at zero. There is no startup history scan or automatic adoption. New official ACK bounds and timestamp pairing apply on writes without checking old outbox rows at migration time.

The strongest alternative was sending the lowest unacknowledged row found in any outbox. That would miss a hole and could advance over a receipt saved ahead of the floor. The shared sequence determines which row must be reconciled first. Legacy sender safety guard, isolated mixed-send opt-in, authenticated network integration of these helpers, and deployment remain open. [Producer sequence allocation](e3-official-producer-verification.md) · [Authority withdrawals](e3-authority-withdrawal-verification.md)

## Isolated verification

- The PostgreSQL 16 clone `e3deliveryfinal20261118` printed `PASS: iaia migrations applied=6 total=81`. The new iaia migration files are 0079 for the floor, 0080 for official reference ACKs, and 0081 for authority withdrawal ACKs.
- The delivery and official codec suite printed `Ran 15 tests in 5.657s` and `OK`. Actual retained TRF6 reference and authority withdrawal rows shared one sequence with fixture v1 events. The tests covered two concurrent snapshots, an ACK writer blocked on the first writer's lane lock, exact duplicate and stale mismatch, and a modeled lost receiver ACK. An interruption after the floor write rolled back both the receipt and floor.
- Adoption advanced exactly 32 entries in its first call and one in its second call, stopping at the pending row even though the next ACK was already saved. Tests also checked a missing sequence, a cross-table duplicate, wrong IDs and versions, digest conflicts, malformed saved linkage, and database enforcement of both official ACK bounds.
- The existing v1 sender SQL checks passed with migrations 0079–0081 installed. The flat publisher import read `{'acknowledged_through': 41, 'allocated': 41, 'status': 'empty'}` and its explicit adoption call reported zero further entries.
