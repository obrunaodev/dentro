# B2.3 committed withdrawal and older revision · 2026-11-16

**Implemented and verified in the isolated local candidate.** Sol Low implemented the sender operation and drill; Sol High independently reviewed the changes and PostgreSQL behavior. The browser at http://127.0.0.1:18123 now correctly shows an empty current catalog. No real concurso was withdrawn and no deployment occurred.

## Behavior and retained identities

The existing receiver already enforced a durable revision floor. The new `publisher.enqueue_revision` operation loads a previously stored source revision, checks its identity, provenance and payload digest, then atomically allocates a new transport sequence and immutable outbox message. It accepts no replacement payload. Normal publication still requires consecutive new source revisions, coalesces identical source revisions, and rejects conflicting reuse.

The complete [drill](../../../rebuild/catalog/withdrawal_drill.sh) ran once at `/tmp/dentro-b23-20261116-driver`. It delivered these events through the existing authenticated HTTP endpoint and separate PostgreSQL identities:

| Item | Withdrawal | Older arrival |
|---|---|---|
| Concurso | `syn-c8f3d291` | Same concurso |
| Source revision | 4, withdrawn | 3, original current payload |
| Transport sequence | 4 | 5 |
| Message | `ccb26597-1d83-4b39-9fe1-3b32372cf8da` | `7a8f3cce-6f73-4682-ae4a-e96e0769b749` |
| Envelope SHA-256 | `3f136a485286d0fe0caf24a41f28c3c9450337c28fdae188f020d6718c90c26a` | `fc73f28a0daa42c28e2960d4a3a9f46501de366afb7c77898581e019f6acd83c` |
| Receipt disposition | `applied` | `stale` |

The stale event's saved receipt is `e8912a88-b1e0-4d92-8872-116c5fd8ab8e`; its receiver commit identity is `1a657b2b-a102-44d7-98a9-ef9576046fc3`. Iaia stores that exact authenticated receipt. An acknowledgment of a stale delivery records reception; it does not make the concurso current.

After the driver, Sol High independently sent the exact sequence-5 envelope again through authenticated HTTP. The response was HTTP 200 with the same authenticated stale ACK. Fresh database snapshots before and after this additional duplicate request were identical, including the withdrawal synchronization time, payload digest and revision floor. Review evidence is retained at `/tmp/dentro-b23-review-20261116`.

Final state contains four immutable source results, five acknowledged outbox records, five inbox receipts, four revision fingerprints and one retained withdrawn projection. Allocated sequence and receiving cursor are both 5, with no pending acknowledgment or synchronization hold. The normal API returns HTTP 200 with `items=[]`; the browser shows `Catálogo sincronizado · demonstração` and `Nenhum registro disponível.`

## Checks and failure cases

The [checkpoint verifier](../../../rebuild/catalog/verify_withdrawal.py) confirms that earlier source rows, envelopes, receipts, creation/acknowledgment times and revision fingerprints survive unchanged. Delivering the older revision leaves the complete withdrawal projection, payload hash and synchronization time unchanged. No duplicate source revision or active card is created. Both databases report `fsync=on` and `synchronous_commit=on`.

Two unauthorized requests, using a wrong signature and an expired assertion, and one authenticated request with a changed old payload each returned sanitized HTTP 409. Complete checkpoints on both sides remain unchanged after these probes. The conflicting HTTP input was never persisted as an iaia source result or outbox event.

Regression checks run using the existing dependency-complete image with current source mounted read-only; no package installation is required. Actual PostgreSQL tests use the narrow application roles and roll back unique test fixtures. They cover atomic allocation rollback, unknown source revisions, stored digest corruption, ordinary publication rules, saved stale ACK replay and conflicting historical payloads. Focused tests validate external arguments before I/O and preserve the prior wire/authentication/lost-response tests. Seven copied-checkpoint mutations verify that the evidence checker rejects altered withdrawal state, timestamps, source hashes, previous receipts, sequence state and resurrected cards.

Parent independently reran the normal catalog API, browser check, committed-checkpoint verifier, both PostgreSQL suites and the following checks:

```text
Ran 23 tests in 0.271s
OK
Ran 7 tests in 0.029s
OK
PASS: valid committed evidence accepted; 7 independent checkpoint corruptions rejected
PASS: all 49 original container identities, states, start times and restart counts preserved.
```

Independent review found and corrected a diagnostic CLI call placed inside `assert`, which optimized Python could skip. The call now executes before an explicit result check, with a regression test. Parent independently reran both historical-input tests under `python -O`; both passed. An initial focused test invocation lacked the frozen fixture because it mounted only the catalog directory; the corrected full-repository read-only mount passed without installing dependencies.

The running API, web and database images remain unchanged. New sender/diagnostic code runs only in transient source-mounted containers. No migration, credential or privilege change, service restart, image rebuild, remote access or original-data reset occurred. The 49 pre-existing containers were compared against `/tmp/dentro-b23-baseline-20261116/containers.json`.

## Scope and reproduction

See [catalog instructions](../../../rebuild/catalog/README.md) for credentials, explicit step commands and the bounded driver. The final fixture intentionally remains withdrawn. Repeating the complete drill requires a separately validated current revision; neither this driver nor the older B2.2 driver silently reopens it or resets saved ACKs. Existing metadata checkpoints can be verified repeatedly without changing either database:

```sh
python3 -B rebuild/catalog/verify_withdrawal.py /tmp/dentro-b23-20261116-driver
python3 -B rebuild/catalog/test_withdrawal_evidence.py /tmp/dentro-b23-20261116-driver
```

The strongest alternative was resending the original old transport message. That returns its saved receipt and cannot demonstrate a new ordered event carrying an older source revision. The narrow immutable-source enqueue operation exercises that distinct case while leaving normal retries unchanged.

The reviewed eight-file catalog manifest SHA-256 is `20c9485d3fe4d865fb1f7175d725554cdc335054d954b6d855bf30e56f74474c`. It covers `README.md`, `publisher.py`, `test_history.py`, `test_sql.py`, `test_withdrawal_evidence.py`, `verify_withdrawal.py`, `withdrawal.py` and `withdrawal_drill.sh` under `rebuild/catalog/`. Sort full repository-relative paths and hash the UTF-8 concatenation of `<file SHA-256>  <path>\n`. Original unrelated drafts retain their baseline state.

B2.3 closed within the 45-minute cap. Sol High's final verdict was `APPROVE, no remaining blockers`. B2's three synthetic delivery cards are verified locally. B3 object-storage recovery remains open, so Phase B as a whole is not complete. Cross-host HTTPS, crash/restore recovery, real source decisions and domain-specific reopening remain their later release gates.
