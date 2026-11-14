# ST00 — Reference inventory and cold-copy identity receipt

**Complete for ST00's read-only scope. No application implementation, migration, COPY, database startup or deployment.**

- Baseline: `4cd0b24`, clean application checkout in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
- Start: 14 November 2026 **19:04:14 BRT** / 22:04:14 UTC.
- Limit: 30 minutes; deadline **19:34:14 BRT** / 22:34:14 UTC.
- Inventory/verification checks passed at **19:23:29 BRT**, with documentation/commit completed inside the limit.
- Outputs: new `observation-storage-baseline-matrix.md`, its machine-readable JSON, and this receipt. No existing draft/report/schema was edited.

## Completed work

Mapped **117 boundaries across 47 Python files and 434 matched source lines**. Every boundary has one owner in ST05–ST10 or is explicitly preserved offline. Added 13 indirect/preprocessing/context/frontend consumers and explicit admin-observation DTO notes. A whole tracked production-code/config sweep covered **471 files**, with no additional matching unmapped observation/reference files. The census includes source hashes and line numbers; it does not pretend to resolve arbitrary future/external dynamic code.

Mapped declared FKs and unguarded logical relationships, original observation/run IDs, exact document origins, workspace/discovery revision links, linked-resource origin hashes, job keys/payloads, scan cursors, reclassification lineage, migration/retirement proofs, opportunities/versions/aliases, saved-user links, original PDFs and cached/chat references. Counts alone are not the future preservation gate.

Recorded the separate source/schema-36, historical schema-56 cold-copy, current source marker-60 and incomplete P12 baselines. Captured the five original sequence identities, original private cohort/fingerprint groups and observation witness 69659 without exposing account contents. No new schema number was reserved.

## Important implementation findings

1. `ingestion_discovery.retain_derived_record` is an additional direct observation writer, beyond the generic repository and typed listing path. It is assigned to **ST09**.
2. `reassess._candidate_batch` selects nonempty inline page text. A template's `null` would silently omit valid work until **ST06** adopts a storage-aware availability/read boundary.
3. Reference backfill compares exact physical payload bytes/length under an observation lock. It needs the **ST06** storage read token while preserving the current parent/source lock order.
4. Current reference triggers inspect document URL/digest arrays and enforce source identity. Preserve those projected fields and keep the guards enabled; do not strip arrays to shrink records.
5. New ingestion preprocessing can normalize/enrich/refresh documents. Historical representation conversion must not call that pipeline or re-extract content; it must preserve original raw bytes.
6. The two existing private fingerprint protocols serialize differently. Their different hashes are not proof of data drift. The actual schema-36 delimiter was verified as byte `0a` from the helper AST.
7. Existing constructors use a schema-script fingerprint as well as version markers. Highest allocated source marker is **60**, with a previously existing duplicate meaning at 47 recorded but not repaired.

## Candidate-copy identity and honest limits

The historical complete-copy directory is present:

`/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working`

Its owning PostgreSQL container is `/dentro-v12-fresh-20261113-postgres`, **exited 0**, and uses immutable image `sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d`.

A newly created, removed-after-use metadata utility mounted the source **read-only**, without networking, using half a CPU/128 MiB. `pg_controldata` exited 0 and reported:

```text
Database system identifier:           7703332848834527266
Database cluster state:               shut down
pg_control last modified:             Fri Nov 13 17:57:26 2026
Data page checksum version:           1
```

Control-file SHA-256: `f3485d999ee3b3eaccac84f065f7139f9fd891591c6efdaa25fedad5a4ccc5d0`. The source database itself was never started or queried, and no physical clone was made. The utility's external service before/after inventory matched; no existing service was started/stopped/reconfigured.

**COLD-01 remains an ST16 preflight gate:** the source's last startup/shutdown is later than the V12 checksum-after receipt, so fresh contents/integrity/IDs/private/sequence state are not certified by this identity check. Qualify a new clone before migration; stop on unexplained drift. This planned later gate is not unfinished ST00 implementation work, and it does not block ST01's contract work.

The separate P12 target remains **132 tables / 179 post-data objects, incomplete**, with unchanged checkpoint SHA-256 `18c4df8e700c9074776a7c309f40661f5e6f68daf4f278557e815d777d040444`. It must not be used as a complete migration source or labelled recovered.

## Verification actually run

Source census/ownership/hash assertions, whole-source reference sweep, metadata utility, private-helper delimiter AST inspection, preserved-artifact metadata reads and documentation whitespace checks ran. No PostgreSQL runtime integration test suite ran because this card did not start/connect to a database.

Verbatim validation output:

```text
ST00 inventory validation: PASS (117 owned boundaries, 47 files/434 matched lines, 13 indirect consumers, 471-file sweep, source hashes unchanged)
ST00 cold identity validation: PASS (source stopped/clean, matching image/system ID, no SQL/startup, P12 still incomplete)
Existing tracked files unchanged: PASS
```

Private supporting scripts/raw inventory are retained under `/Users/bruno/.local/state/dentro/observation-storage-ST00-20261114T220414Z`. The committed matrix JSON contains sanitized cold output, source/artifact hashes, original counts/fingerprints and all line-level ownership assignments. Authentication nonce and raw credentials/profile/session data are excluded.

Strongest alternative considered: inventory only repository getters/writers. Rejected because derived inserts, triggers, SQL text predicates, byte comparisons and private verification helpers bypass those entry points.

**Disposition:** ST00 complete; ST01 is the next planned card and requires its own request. All storage changes, historical data conversion, cold cloning, live activation and destructive cleanup remain unperformed. Preserve the originals and use the matrix to avoid rediscovering these boundaries.
