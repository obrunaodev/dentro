# ST03 — Additive PostgreSQL observation storage schema

**Complete: schema, registration and isolated PostgreSQL regression tests. Not deployed, converted or enabled on any existing database.** Default writes remain inline. No original observations, user records, reference ledgers, manifests, other drafts or running services were changed.

Baseline: clean `a394fdc`, `codex/v12-pdf-fallbacks`, `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Started **14 November 2026 23:28:44 UTC / 20:28:44 BRT**; deadline **15 November 00:13:44 UTC / 14 November 21:13:44 BRT**. Test verification and cleanup finished by **23:46:42 UTC**, within the 45-minute limit. The commit containing this receipt is discoverable with `git log -1 -- docs/verification/observation-storage-ST03.md`.

## Implemented

- `backend/app/observation_storage_schema.py`: the six ST01 policy/blob/snapshot/slot/pin/control tables, six additive observation columns, lookup indexes, shape/FK constraints and PostgreSQL guards. Existing migration ledgers remain separate; no full payload is copied into them.
- `backend/app/postgres.py`: registers the new DDL/security scripts after existing scripts and includes both in `schema_contract()`.
- `backend/tests/test_observation_storage_schema.py`: **19 real PostgreSQL tests**, using the existing explicit `DENTRO_TEST_DATABASE_URL` convention and separate UUID schemas. No new dependency, SQLite fallback, mocked internal function or extra test configuration flag.

The actual next free source allocation was **61**; it has exactly one definition. No historical migration was edited. Current schema fingerprint: **`ee327f54efe079be11c77acf0593d4de5365d2257799427673731052e74bdc07`**.

The schema does not register or activate a writing policy automatically. Its singleton starts at `inline_only`, revision 0, with no write policy. A source JSON property named `storage_format`, `snapshot_id` or `payload_storage_version` cannot select a trusted physical format. Existing explicit-column observation INSERTs still work.

## Database guarantees and boundaries

Immutable policy/blob/root/slot bodies reject UPDATE/DELETE. Slots can be inserted only with their newly created root transaction. One deferred constraint trigger per root checks completeness at commit: count/consecutive ordinals, reconstructed length, non-overlapping offsets, null byte spans, allowed pointer targets and required document/page array structure. It does not run a complete-root query for every slot. Template bytes/JSON are prepared once per root check rather than re-encoded/reparsed per slot.

Observation bindings must match the snapshot's policy, original/projection identities and exact template bytes. Storage generation is assigned by the guard, not trusted caller input; existing inline updates clear stale hash hints. Event ID/run ID changes are refused. Existing source/document identity and population triggers remain enabled and unmodified.

Known application/validator roles receive only SELECT on the new content/control tables. Even a table-wide UPDATE grant on observations cannot let those roles bind, replace or downgrade referenced content. Controlled normalized writing remains a **future ST04/ST10 trusted-writer boundary**, not a feature enabled by this schema. Privileged fixture owner writes are not proof of a complete production role/capability rollout.

The schema checks structural/binding consistency; it does not replace the codec's cryptographic, exact pointer/span and original-byte validation. ST04 must verify prepared content outside publication locks and join the caller's transaction. Global reader compatibility, try-lock ordering, actual runtime roles, normalized-required enforcement and operation receipts remain ST04–ST10/ST14 gates. No new API route or browser control exists.

## Acceptance evidence

| Requirement | Verified PostgreSQL result |
| --- | --- |
| Additive and repeatable | Applied twice over populated pre-storage core tables; observation ID/run/payload/**xmin** and user saved link unchanged. Applied all registered current scripts twice to an empty namespace. Inline defaults remain format 1/generation 0; repeated apply does not reset an explicitly changed control mode/revision. |
| Complete atomic storage | Root, slots and binding commit together. Missing slots fail **at commit**, rolling back blobs/root/binding/control transition and leaving the original observation/xmin unchanged. |
| Invalid references/manifests | Dangling root/blob FKs, duplicate/gapped/reordered ordinals, overlaps, wrong offsets/pointers and append-after-commit are rejected. No partial current binding survives. |
| Immutable and consistent | Content/policy/slot updates fail; incorrect template/policy/hash/root binding fails; missing control/default mode/wrong current write policy blocks new referenced writes. |
| Existing document guards | Same document URL/digest/source tuples survive conversion in the synthetic transaction; foreign source references and parent-source replacement remain rejected by the existing guards. |
| Roles and namespace | Application/validator content mutation/control changes are denied; table-wide legacy UPDATE privileges do not bypass binding protection. Captured function search paths ignore a shadow caller namespace. |
| Indexes and bounded startup | Root/blob reverse-reference and pin-owner lookup indexes exist; root completeness is deferred. Three observation shape/FK constraints use NOT VALID, avoiding automatic historical validation while still checking new writes. No history conversion/backfill, hash scan, manifest hydration or concurrent-index command is added to startup. |
| Logical recovery compatibility | Old creation-transaction metadata can load before trigger installation, as with logical restore. The schema does not require an old transaction number to equal the restore transaction. This is a targeted fixture, not full recovery certification. |

The binding guard intentionally remains one **43-line** SQL routine: the OLD/NEW comparison, permission/mode/binding checks and single generation assignment form one BEFORE-trigger transition. Splitting it across triggers would introduce an implicit trigger-order dependency rather than clarify independent states. Python functions in the changed/new modules stay below 40 lines.

## Test environment and exact results

Docker could not create the new test containers: `error creating overlay mount ... no space left on device`. No existing image, volume or container was removed to make room. The already-installed **PostgreSQL 14.13 (Homebrew)** binaries provided an independent native test cluster, with **no network listener**, a private Unix socket, 32 MiB shared buffers and 20 maximum connections.

Retained cluster/log directory:
`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st03-q0245z0c`.

Final command, with `DENTRO_TEST_DATABASE_URL` explicitly pointing at that cluster's `socket` directory/port 56461/database postgres:

```sh
PYTHONPATH=backend:backend/tests python3 -m unittest \
  test_observation_storage_schema test_observation_content test_source_text test_authority_storage
```

Verbatim final summary, **exit 0**, from `final-standard-config-tests.log`:

```text
----------------------------------------------------------------------
Ran 56 tests in 21.345s

OK
```

This includes 19 PostgreSQL cases and 37 existing codec/normalization/authority cases. The stronger deferred-rollback case is included. Exploratory logs and `verification-identity.json` (server identity, executed file hashes and schema fingerprint) remain in the same directory. Earlier 14/16/19-case runs were also successful; they are not substituted for the final configuration run.

Python compilation and `git diff --check` passed. A source census check reported:

```text
PASS: 46 of 47 ST00 files unchanged; only planned postgres.py registration differs
```

Production's PostgreSQL **16** was **not** tested in this run. The Mac interpreter has no psycopg package; no package was installed. Tests execute actual PostgreSQL DDL/transactions/roles through the installed `psql` client and apply the same registered SQL constants. They do not claim to execute the Python repository constructor or the full backend suite. PostgreSQL-16/current-runtime qualification remains a release gate before activation.

After tests, only this new native cluster was stopped; its data and logs remain. Only the failed ST03 container and empty ST03 network were removed. The pre-existing `dentro-r05-postgres`, `dentro-r03-postgres` and `dentro-b5-postgres` containers were still running with their prior multi-day uptime. No connection or maintenance command was sent to iaia, a GPU service, a live/candidate database or P12.

## Large-table rollout requirements

Do **not** use an ordinary API restart as the first migration window for the large existing database. Constant-default columns were metadata-only in the PostgreSQL fixture, but ALTER TABLE still needs a short exclusive lock. The partial `observation_snapshot_binding` index can scan the existing heap and a normal index build can block writes, even though it does not fetch/hash historical payload bodies. No production-scale duration is inferred from the small tests.

The later controlled-copy/rollout package must set bounded lock/statement budgets, account for existing long transactions and prepare that index before application cutover. An approved concurrent index preparation belongs to its own maintenance session **outside** the constructor's transaction; the constructor's IF NOT EXISTS then reuses it. Verify the actual definition/validity, not only the index name. The new NOT VALID shape/FKs also require separately measured validation on the qualified copy before final release. Do not silently relabel these as already validated or run them as a whole-history startup task.

ST16's COLD-01 baseline, actual IDs/private/reference/sequence preservation, normalized backup recovery and reverse conversion remain separate. P12 remains incomplete/on hold. No account, observation or historical reference was migrated by this card.

Strongest alternative considered: a deferred full-manifest check on every inserted slot. Rejected because it repeats the root scan for each page/string. Immutable roots, insert-in-root-transaction slots and one deferred root check close the same structural gap with bounded per-root work. Immediate historical constraint validation was also rejected because it would add an unbounded legacy scan to startup.
