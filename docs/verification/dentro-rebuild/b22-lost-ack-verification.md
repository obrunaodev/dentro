# B2.2 lost acknowledgment and committed replay · 2026-11-16

**Verified locally with Sol Low implementing and Sol High independently checking the actual PostgreSQL and HTTP outcomes.** The [catalog instructions](../../../rebuild/catalog/README.md) include the repeatable drill and individual resume steps. Exactly one current synthetic card remains at http://127.0.0.1:18123.

## Fault and recovery boundary

The sender adds an explicit keyword-only diagnostic flag, disabled by default. When enabled it sends the actual signed message to the existing API, receives HTTP response headers, closes the response before reading its body, and raises a diagnostic connection error. The VPS API constructs its response only after its database transaction commits. Fresh independent database sessions confirmed that commit while the sender's acknowledgment fields were still NULL.

A separate fresh sender process then selects the same pending outbox record, signs its unchanged envelope with current authentication and retries. The VPS authenticates before consulting the inbox, returns its saved ACK, and makes no new projection/revision/cursor changes. Iaia validates the returned ACK against the original envelope and commits its acknowledgment.

A dropping proxy was considered; the narrow sender seam reaches this committed/pending boundary without another route or service. No fault endpoint was added to the API. The test does not claim to reproduce every TCP failure mode.

## Actual drills

The initial independent checkpoint used revision 2 of the existing synthetic contest, preserving the original B2.1 revision and ACK. Sol High observed the sender pending after response loss, the committed receiver state and the exact saved receipt. Retry succeeded after the first assertion's 60-second validity window, using fresh authentication. Missing, expired and wrong-signature duplicates returned HTTP 409 with unchanged receiver state.

The new [complete driver](../../../rebuild/catalog/replay_drill.sh) was then run once in a fresh evidence directory. It appended revision 3 of the same contest, with unchanged visible facts/evidence and a one-second simulated source-check increment. It did not clear or reset any previous acknowledgment.

| Final driver identity | Value |
|---|---|
| Message | `0e2fc111-26d4-4ed8-bcfa-30661ced17ac` |
| Envelope SHA-256 | `db80e119129413080e91f23f07a26e4487ec4e0f7996cd8da89bf86bfe5c5841` |
| Saved receipt | `68bf7686-4be4-41cd-8d9e-4bd1e0199a6c` |
| Receiver commit identity | `ad9a53e3-59a3-4e8e-bb7c-af2ab48f6ea9` |
| Evidence directory | `/tmp/dentro-b22-20261116-driver` |

The driver recorded one lost authorized response and one successful authorized retry, plus two rejected authentication probes. Its metadata checkpoints prove:

- After loss the receiver has committed the new message, but sender ACK and acknowledged-at remain NULL.
- Retry preserves message ID, sequence, envelope digest, source results, receiver ACK fields, commit/sync timestamps, catalog projection and cursor.
- Sender completion stores the original receiver ACK exactly.
- All earlier result, outbox, inbox and revision rows, including their ACKs and timestamps, remain unchanged.
- Final state is three retained history records per side, allocated/cursor 3, pending 0, blocked 0, and one current revision-3 card. Those history revisions are deliberate updates to the same concurso.
- Both databases have fsync and synchronous_commit enabled.

Sol High independently queried the final live databases, checked the pending intermediate snapshots and compared complete receiver state through unauthorized requests and retry.

## Reproduction and checks

With the documented external credential file paths exported, run:

```sh
sh rebuild/catalog/replay_drill.sh /tmp/dentro-b22-new-evidence
python3 -B rebuild/catalog/verify_replay.py /tmp/dentro-b22-new-evidence
```

Choose a fresh evidence directory. A full run intentionally appends the next synthetic revision. It refuses to prepare another revision while any outgoing transfer is pending. Individual prepare/loss/retry/snapshot steps support checkpoint investigation; never reset an ACK or reuse an evidence directory. Final snapshot output contains identifiers, hashes, receipt metadata and counts, excluding raw envelopes, projection payloads, authentication signatures and credentials.

The driver uses transient sender containers with current source mounted read-only. It queries the existing receiver through its current restricted identity. The running API/web images remain the B2.1 images, unchanged. The new fault seam and drill helpers were tested through mounted source without an API, database or web restart.

Parent independently ran the final checkpoint verifier; it returned PASS with `current_cards=1`, `delivery_attempts=2` and the exact message/receipt above. Tests ran in the existing dependency-complete runtime with the repository mounted read-only and networking disabled:

```text
Ran 5 tests in 0.023s
OK
PASS: all 49 pre-existing container states/start times/restart counts preserved.
PASS: normal catalog returns one current synthetic card at revision 3.
```

The five tests cover runtime wire/auth behavior and the sender fault seam. Only database and HTTP I/O are mocked in the focused fault-seam unit test; the actual drill supplies committed end-to-end evidence. Sol High also reran both real SQL regression suites and the unchanged 23-test frozen contract suite successfully. Host-only discovery lacked psycopg, so the existing runtime was used without installing a package.

The reviewed six-file manifest SHA-256 is `0b3290c22615b6535e0fb3cce5e61e2786dc2d10d9d19370d3d109c555633018`. It covers `rebuild/catalog/README.md`, `publisher.py`, `replay.py`, `replay_drill.sh`, `test_replay.py` and `verify_replay.py`. Sort their full repository-relative paths, construct one line `<file SHA-256>  <repository-relative path>\n`, then hash the concatenated UTF-8 lines.

B2.2 completed within the 45-minute cap. All 49 baseline services retained their identities, running states, start times and restart counts. No migration, privilege change, package install, rebuild, deployment or existing-data reset occurred. B2.3 live withdrawal and older-arrival verification remains open.
