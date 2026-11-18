# F4.3 durable upload reservation · 2026-11-17

Migration `0082` adds an iaia PostgreSQL table for the exact owner, object, generation and VPS authorization revision. The table also records the owner’s private S3 scope, an opaque random storage key, the exact length and SHA-256, and a pending or quarantined state. The F4.2 fixture selects this tracker when given an explicit iaia connection factory. The upload result still contains only `state: quarantined` and `byte_count`. [Migration](../../../rebuild/migrations/iaia/0082_private_upload_stage.sql) · [Durable store](../../../rebuild/accounts/upload_staging.py) · [Gateway](../../../rebuild/accounts/upload_quarantine.py) · [F4.2 evidence](f42-upload-quarantine-verification.md)

The process with the committed `INSERT … ON CONFLICT DO NOTHING` can make the one initial signed `If-None-Match: *` PUT. A conflicting request for the same tuple with different bytes or scope fails at the existing pin. An exact duplicate can only GET the established key and independently verify length and SHA-256. The transaction completes before storage or HTTP I/O begins. After successful re-read and a fresh F4.1 VPS check, a second short transaction compares every pinned field before recording `quarantined` and its verification time. An exact re-verification keeps the original timestamp. Both database operations use the remaining signed-receipt deadline. [F4.1 evidence](f41-upload-preflight-verification.md)

## Restart behavior

| Cut | Durable state | Exact retry with fresh authorization |
|---|---|---|
| Before the insert commits | The row is absent after rollback. | Can commit the first pin and send its conditional PUT. |
| After the insert commits and before PUT | The row stays pending. S3 GET returns 404. | Returns `QuarantineAbsent`. The original pending pin and key survive. |
| After S3 accepts PUT and before verification commits | The row stays pending and S3 retains the quarantined bytes. | Uses GET only. Matching bytes and a fresh VPS result allow the exact state transition. |
| After VPS revokes during the S3 write | A completed S3 object can remain in the private bucket. The row stays pending. | VPS denial prevents a success result and the state transition. |

Reissuing the write as soon as S3 returns 404 was the strongest alternative. A 404 at that instant cannot prove the original writer will never complete its conditional PUT. Automatic recovery of that pending case requires a single expired write lease, fresh VPS authorization, bounded retries of the exact pinned bytes and `If-None-Match: *`. That lease policy, orphan reconciliation, TTL erasure and authorized completion remain release gates. The evidence covers quarantine bytes only. The VPS rows stay pending with content metadata and ready messages unset. The fixture has no serving or browser interface.

## Isolated runtime evidence

The regression suite runs against separate disposable VPS and iaia PostgreSQL 16 databases and the pinned SeaweedFS 4.54 services. All four candidate networks reported `internal=true`, and the four services reported `host_ports=0`. App and iaia migrations first reported `PASS: app migrations applied=18 total=18` and `PASS: iaia migrations applied=82 total=82`. Reapplying reported `PASS: app migrations applied=0 total=18` and `PASS: iaia migrations applied=0 total=82`. Both private machine scopes proved a real conditional write and exact read before the suite. [Regression tests](../../../rebuild/accounts/test_upload_staging.py)

Separate operating-system processes stop immediately after the durable claim or after S3 returns 200, then fresh processes verify the persisted state without another PUT. An independent database connection acquires `FOR UPDATE NOWAIT` at the storage boundary to confirm the stage row is unlocked. Competing processes with different PDFs preserve the winner’s bytes. Two independent owners importing the same logical object and bytes receive different private keys and the wrong credentials cannot read the first object. The tests also exercise exact scope/key comparisons, contended state transition timeout, revocation and real database rollback before the claim and before the verification commit.

The first suite run reported `FAILED (failures=1, errors=1)` with a worker wait overrun and a VPS loopback disconnect during observed candidate connection stalls. The rerun used the same warm candidate and left gateway deadlines intact. Only the test worker wait was widened to accommodate process startup under amd64 emulation.

The focused run reported `Ran 8 tests in 31.075s` and `OK`. The combined run of F4.3, the F4.2 fixture adapted to this candidate, F4.1 and the existing spool tests reported `Ran 36 tests in 82.565s` and `OK`.
