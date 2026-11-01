# Recovery and PDF publication verification — 2026-11-01

The bare-metal runtime is deployed from `1f4d554`. The local frontend contains the
coverage interface from `718351f`. Oracle and Cloudflare deployment are unchanged.

## Release 1: database recovery

- Preserved and verified the physical backup before modifying an isolated copy.
- Recovered one unreadable publication from an earlier readable observation of the
  same official URL and source, retaining its identity and recovery provenance.
- Removed exact duplicate authority proofs without removing publication rows or
  document text; 145,601 publication rows were retained at cutover.
- Restored a logical dump into a fresh PostgreSQL cluster with checksums enabled.
- Compared the original and recovered data across 42 existing tables and five
  sequences. Three source-repair shutdown changes were reconciled with a private
  before/after receipt. Accounts, preferences and document evidence were retained.
- Structural/index checks completed with `pg_amcheck_exit=0`.
- The stopped-server checksum test reported `658383` blocks and `Bad checksums: 0`.
- Retained the original volume, physical backup, logical dump and receipts under
  `/home/iaia/dentro-maintenance/database-release1` on the server.

Ordinary startup now checks `application_schema_state` instead of replaying schema
DDL behind backup locks. Metrics projects eight fields from a single JSON parse per
publication. The live metrics refresh completed with `processing_seconds: 126.307`,
state `succeeded` and no last error; coverage was updated at `2026-11-01 23:12:01 UTC`.

The daily backup service is enabled. Its first post-switch complete dump was still
running at verification time; interrupted `.partial` archives were retained and are
not marked successful. Recovery backups already exist, but all backups currently
share the same NVMe. No off-machine destination was configured. The underlying
cause of the original compressed-value corruption has not been established.

## Release 2: progressive PDF evidence

Required identity, institution, IT role, employment, geography and registration
evidence can be classified from accepted pages before unrelated pages finish.
Missing required evidence still blocks publication. Incomplete coverage is shown in
details and the document library, and chat receives accepted text with an explicit
instruction not to infer facts from unavailable pages.

Classification requests are revisioned and coalesced. Existing retained pages are
seeded automatically after assessment-policy changes. Each official edital URL has
its own classification identity; the originating listing remains provenance.
The issuing officer's institution takes priority over a decorative PDF heading.

Six idle legacy output-limit jobs were handed to bounded regional recovery with a
private receipt. Vision retries use two, then at most four overlapping regions,
keeping existing GPU admission and independent OCR verification. A live two-region
Qwen transcription finished in `29.29` seconds but failed independent verification;
the page remained unaccepted. This is not a claim that every PDF is recoverable.

At verification, the API, automatic admin login and saved regional preferences
worked through `http://127.0.0.1:5179/`. The active catalog returned four eligible
items with a changed published revision; catalog processing remains ongoing.
Twenty-two writing workers ran the final image. All 24 unrelated containers retained
their original running/stopped states and process IDs, including Cisca and BH Maps.
Driver, GPU clocks and shared GPU admission configuration were unchanged.

## Tests

- Recovery/storage selection: 43 tests passed.
- Broad PDF/API/backend selection: 267 tests passed.
- Issuer/assessment selection: 90 tests passed.
- Notice association/reconciliation selection: 28 tests passed.
- Schema-lock and publication selection: 21 tests passed.
- Final PostgreSQL integration selection: 95 tests passed in 167.228 seconds.
- Frontend: `45` passed, production build succeeded, TypeScript check exited `0`.

Two pre-existing fixture failures were reproduced on the previous runtime and
excluded from their affected selections: `test_migration_preserves_ids_and_refuses_nonempty_target`
uses an invalid `checked_at='2026'`; `test_missing_publisher_context_preserves_verified_record_with_observable_reason`
uses invalid publication provenance. The entire repository suite is not claimed to
pass. Detailed logs and recovery receipts remain in the server maintenance directory.
