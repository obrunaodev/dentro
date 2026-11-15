# ST04 — Atomic observation storage and verified loading

**Complete: isolated store/loader primitives and PostgreSQL regressions. Not integrated into ingestion, enabled on existing data, migrated or deployed.** No existing application writer or route imports this module. No existing database, source evidence, reference, private record, manifest, draft or service was changed.

Baseline: clean `738578a`, `codex/v12-pdf-fallbacks`, `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Started **14 November 2026 23:53:29 UTC / 20:53:29 BRT**; deadline **15 November 00:38:29 UTC / 14 November 21:38:29 BRT**. Verification and test-database shutdown finished by **00:26:31 UTC**, inside 45 minutes. Identify the containing commit with `git log -1 -- docs/verification/observation-storage-ST04.md`.

## Implemented interfaces

New backend-only module: `backend/app/observation_storage.py`.

| Interface | Actual behavior |
| --- | --- |
| `prepare_storage(raw)` | Calls the ST02 codec/self-verification before publication locks. Prepares immutable strings, blob batches and namespaced lock keys; unsupported input remains the codec's original-input `UnresolvedObservation`. Does not access a database. |
| `store_observation(db, prepared, run_id, expected=None)` | Requires an already-open caller PostgreSQL transaction and process-local prepared state. Inserts a separate observation or changes only an existing observation's representation when the verified token's original bytes/run still match. Never commits or opens an independent transaction. Returns database-assigned ID/format/generation. |
| `load_observation(db, observation_id, source_id)` | Looks up an observation in the explicit source context, reconstructs/verifies referenced bytes and returns `LoadedObservation(raw, token)`. No arbitrary-hash public lookup, route or endpoint is added. |
| `recheck_observation(db, token)` | Holds the shared control try-lock and checks healthy control, observation binding, legacy byte-length/equality where applicable, and matching parent source/status/check clock. Observation then parent locks use NOWAIT. This does not replace canonical page decisions, permissions, owned-unit, route or job-lease fences. |

The prepared/token markers are internal pipeline state, not source approval or permission. Qualified callers still authorize their source/workspace and carry canonical evidence/lease fences; the module grants no new SQL privilege. It is not an interface for accepting caller-provided `accepted` JSON. Tokens/raw bodies are not job payloads or public DTOs.

Default `inline_only` writes remain complete inline records, with no snapshot/blob creation. Small evaluated records also remain inline in mixed mode. Registered supported policy/control is required for referenced writes. Existing referenced content cannot be reversed implicitly when writes are disabled; the separately reviewed reverse worker remains ST13. Policy/control activation was performed only in private synthetic fixtures.

## Atomicity, contention and reuse

All content/binding/reference effects join the caller's transaction. New control/snapshot/sorted-blob advisory acquisitions are try-only. A busy key, NOWAIT conflict or bounded SQL lock timeout aborts the **whole** caller transaction and raises `StorageContention`, which extends existing `IngestionContention`; the store does not reset attempts, leases or refresh generations.

The SQL section uses at most **1000 ms lock_timeout**, preserves a stricter existing timeout (the 50 ms case is tested), and restores the caller's timeout on success. Rollback clears local state on failure. No unbounded internal retry loop exists.

Reuse compares immutable root metadata/template, complete declared slots and exact stored blob bytes/kind/length against the already-verified candidate. It does not hash/reparse original bodies inside the write section and never overwrites content. A retained missing root/blob, including a missing blob referenced by a *different* snapshot, is rejected rather than silently recreated. A conflicting `(policy, original digest)` representation is an integrity error. Sharing content never reuses unrelated observation/run IDs or creates another origin's authority grant.

Loading uses at most **128 slot rows / 128 unique blob IDs** per batch. The keyset cursor advances by the maximum declared ordinal and results are sorted by ordinal; SQL row arrival order is not identity. SQL byte budgets exclude oversized template/blob/legacy bodies before transferring them to Python, including corrupt declared-size cases. Reconstruction still verifies all codec hashes/bytes afterward. Errors withhold content; a referenced template is never returned as complete evidence.

Legacy inline input is not normalized or strictly reinterpreted by the codec on read: duplicate keys, escaping and whitespace retain existing raw behavior. A legacy body exceeding the 32 MiB read budget stays unchanged in PostgreSQL and yields `storage_budget_exceeded`, not truncated or empty text. ST05 must keep such records visible as explicitly unavailable where a bounded reader cannot hydrate them; it must not silently drop them from metadata listings.

## Acceptance results

Thirty new real PostgreSQL cases are in `backend/tests/test_observation_storage.py`.

| Required behavior | Verified result |
| --- | --- |
| Deduplication without identity loss | Repeated full bytes/policy share one root/blob while independent events/sources keep separate IDs and exact-document origins. Different metadata snapshots share only identical string literals. |
| Concurrent identical writes | Two real connections contend on the same snapshot, or different roots sharing one blob. The loser aborts its full prefix; one explicit retry after the winner commits succeeds. No duplicate root/body or deadlock. |
| Caller-owned commit/outbox | Another connection sees neither observation nor synthetic caller-owned outbox entry before commit. Failure rolls both back; store never commits early. |
| Late failure | Corrupt blob in the second batch of a 130-blob write rolls back previously inserted batches/run/observation; the pre-existing corrupt row remains unchanged for investigation. |
| Bounded unexpected waits | A privileged non-cooperating unique insert causes a bounded timeout; a stricter caller timeout is not relaxed. Control and observation-row conflicts reject nonblocking and roll back prefix writes. |
| Corruption/collision | Privileged synthetic fixtures seed wrong bytes under an existing digest, wrong root identity, changed slot pointer, missing roots/blobs, wrong byte budgets and changed policy descriptors. Load/reuse reject them without overwriting, repairing or falling back. No hash function is mocked. |
| Ordering and bounded reads | 130 distinct pages use two slot and two blob fetches, at most nine total read queries. Real SQL reverses each slot batch in an I/O-boundary adapter; hydration/reuse still follow declared ordinals. Changed declared metadata still fails. |
| Exact round trip | All four unchanged ST01 golden Unicode/escaping/whitespace vectors round-trip through PostgreSQL with their original hashes. Oversized legacy input remains stored unchanged without full-body hydration. |
| Read-to-write identity | Inline-to-reference conversion retains ID/run/original bytes and changes generation. Old tokens, changed parent status and missing control are refused. Rechecks add no validation acceptance or source permission. |
| Actual repository compatibility | The real psycopg-backed `PostgresRepository` constructor, schema fingerprint fast path, existing `Connection` adapter, default inline store and verified load execute successfully on a fresh isolated namespace. |

The first exploratory run had five fixture errors: a transaction-scoped SET search_path disappeared on the deliberately required rollback. The fixture now sets its private schema through connection options, as normal repository fixtures do, so it survives rollback. The store was not weakened to preserve a partial transaction. Initial failures and later results remain in the proof directory.

## Environment and command evidence

Proof directory, **not a production-copy or migration baseline**:
`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st04-pl3f63ic`.

New native **PostgreSQL 14.13 (Homebrew)** cluster; private Unix socket, port 56462, no network listener, 32 MiB shared buffers / 20 maximum connections. Python **3.12.7**, psycopg **3.3.9**. The project's existing `psycopg[binary]>=3.2,<4` requirement was provisioned into this directory's separate virtual environment; no dependency file, system Python or application image was changed and no new project dependency was introduced.

The last complete command used that environment's `venv/bin/python`, `PYTHONPATH=backend:backend/tests` and an explicit `DENTRO_TEST_DATABASE_URL` targeting its socket:

```sh
python -m unittest test_observation_storage test_observation_storage_schema \
  test_observation_content test_source_text test_authority_storage
```

Verbatim summary from `final-release-tests.log`, **exit 0**:

```text
----------------------------------------------------------------------
Ran 86 tests in 32.210s

OK
```

These are 30 new store cases, 19 ST03 PostgreSQL schema cases and 37 codec/normalization/authority cases. The full backend suite was not run. PostgreSQL **16** remains an explicit release qualification gate; this run does not claim that version was tested. ST03's previously unexecuted *Python repository constructor* boundary is now covered here, without rewriting that receipt or claiming its other deferred gates complete.

Compilation, whitespace checks and source/AST inspection passed. All 47 inventoried existing source files match starting commit `738578a`; no application writer/route imports the new module and no new function exceeds 40 lines. `verification-identity.json` retains server/runtime identity and executed source hashes. No process exceeded ten minutes or required a retry loop.

After tests only the owned native test database was stopped; its database, environment and logs remain, including deliberately corrupt synthetic fixtures. Existing Docker services retained their prior multi-day uptime. No iaia/SSH/GPU, running application, full restore/COPY, P12 checkpoint or actual source database was used.

## Scope and decision review

Only the new module, its tests and this receipt belong to ST04. No schema change/allocation or earlier draft edit was needed. ST05–ST10 still own repository/API/SQL-consumer adoption, canonical commit integration, producer adoption and actual writer/capability enforcement before first live referenced content. COLD-01, full-copy migration/recovery, rollback and deployment remain later independent gates.

Strongest simpler alternative: hydrate/hash the existing stored body while holding the publication transaction's locks. Rejected because it reintroduces large-body CPU work at that boundary. Candidate verification happens before locks; reuse compares immutable bytes and metadata in bounded SQL batches. Separately committing staged blobs was also rejected because it would split content, event, references and caller outbox across transactions.
