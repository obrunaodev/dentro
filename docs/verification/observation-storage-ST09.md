# ST09 — Direct producers and attachment/replay compatibility

**ST09 runtime-writer acceptance is closed on isolated PostgreSQL. Not deployed.**
Started 2026-11-15 14:12:30 UTC; deadline 14:57:30 UTC. Baseline `830e89c`,
initially clean, in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
Other drafts, historical receipts, live data and runtime configuration were not
changed. No schema allocation, migration rewrite or startup backfill was added.

## Implementation

- Both remaining runtime observation inserts now use `store_observation`:
  `ingestion_listing._commit_page` and `ingestion_discovery.retain_derived_record`.
  The generic source/reclassification writer already uses it from ST08.
- `prepare_encoded_observation` centralizes codec preparation/failure handling while
  preserving each producer's original serialization. Direct typed/derived records
  keep their existing sorted compact encoding and 1 MiB bound; generic records keep
  their existing encoding and 32 MiB bound. Direct producers do not acquire an
  artificial discovery fingerprint or a different metadata identity.
- Listing preparation occurs before the commit transaction. Inside it, existing
  current-authority filtering, source/record lock order, candidate handoff, lease,
  force-generation and pagination checks remain in place. Storage/reference rows,
  discovery bindings, admission jobs and the page checkpoint commit together.
- A derived act's new observation uses the common store in its existing caller
  transaction. Its bounded encoding still occurs there because act identity and
  annex/conflict resolution depend on the locked current edition state. No
  extraction, network or model work is added under these locks. Moving that
  ownership resolution outside the transaction was rejected because it would
  change authority/boundary fencing rather than qualify the storage writer.
- `ingestion_discovery._bind_observation` now resolves verified original bytes with
  the requested source and rechecks its internal storage token before comparing
  semantic revision and binding. A physical null-filled template is never used as
  the full source record. Incoming text/accepted flags do not create authority.
- Unchanged derived semantic revisions retain their existing observation bindings
  and spent inspection budgets. Independent sources remain independent. Changed
  edition/document identity preserves the prior observation and references.
- Attachment and reclassification producers retain their existing shared resource,
  origin and lease checks; they already persist through the generic writer. A
  real download→attachment→reclassification retry was qualified with large text
  under normalized-required mode. Job payloads/run summaries contain references
  and metadata rather than copies of that text.

The strongest alternative was another direct insert compatible with only inline
mode. It was rejected because it would leave an obsolete writer able to bypass
normalization. The common binding retains the same IDs, source context, reference
triggers and encoding contracts across modes.

## Complete owned inventory and guard

`observation-storage-ST09-boundaries.json` closes all 12 ST00 entries owned by ST09,
including metadata-only workspace/admission/extraction/source-owner/schema paths.
It records the explicit offline legacy/import/recovery exceptions and future gates.
Those tools are not newly enabled for normalized data.

Seven obsolete audit approvals were removed from the replaced direct-writer/read
boundaries; unrelated approvals were retained. A new architecture regression checks
that runtime literal observation mutations belong only to the canonical store.
The existing exact SQL/decoder boundary audit remains active. These are code review
contracts, not a replacement for ST10's database enforcement against unaware or
obsolete clients. No new producer is left unowned in this runtime census.

**ST10's operation receipts and database capability enforcement remain undone.**
ST09 does not claim global stale-client enforcement or production normalization
activation. Later migration/restore/deployment gates remain required.

## PostgreSQL proof

Nine new scenarios verify:

- Separate sources share identical content while preserving distinct observations
  and two file references per origin; reconstructed raw bytes equal the original
  producer encoding. Repeated unchanged derived revisions retain old bindings.
- Changed bytes/revision at an existing URL retain old document references.
- Municipal/executive, state/legislative and federal/judiciary metadata, different
  states and organizer names follow the same storage path, without application
  institution/location/banca special cases.
- A failed derived discovery binding rolls back run, snapshot, strings, observation,
  references and semantic history while pre-existing rows stay intact.
- Actual immutable-reference guards reject source identity changes, moving an
  observation to a foreign run, rewriting its document digest, and rewriting its
  reference source. SQL states are checked to exclude accidental syntax failures.
- Typed listing commits normalized content, two document references, correct
  observation/candidate binding and its completed generation atomically.
- A failed admission-job handoff leaves no new content/bindings or advanced page
  checkpoint.
- A real generated official-edition PDF passes CPU extraction/indexing/admission
  with separate owned acts/workspaces/grants and correct original ledger bindings.
  Its small derived metadata remains inline as the policy allows.
- An actual mocked-HTTP official download passes attachment and reclassification
  with large text normalized. A same-lease retry returns the same retained result,
  clears the proper discovery cursor, retains document/source references, and does
  not consume another attempt or put full text in jobs/summaries.

Existing listing force/pagination, typed discovery, source-owner pause/revocation,
attachment-context, worker/backfill, commit-fence and source/document-reference
suites passed. Source revocation during native edition extraction still prevents
act publication. Existing triggers, acceptance rules and retry budgets remain
unchanged. Classes with historical `Sqlite` names in these suites use the existing
PostgreSQL fixture adapter; no SQLite worker/runtime fallback was restored.

Exact bounded results:

```text
focused.log:
Ran 35 tests in 121.142s
OK

integrated.log:
Ran 43 tests in 164.479s
OK

closing.log:
Ran 21 tests in 127.014s
OK
```

No skips occurred. The closing run strengthens the parent/run tampering case and
rechecks ST08 generic storage plus PostgreSQL reference guards. Runs overlap that
case; their sum is not presented as distinct-test coverage. This is selected
integration validation, not the entire repository suite or a live deployment.

## Isolation and evidence

Remote root: `/home/iaia/dentro-st09-20261115T142000Z`.
Local root: `/private/tmp/dentro-st09-20261115`.
Only existing images were used: an isolated internal network, PostgreSQL 16.14,
no published ports, no GPU devices and no production credentials. The database
was capped at 0.5 CPU/768 MiB and each runner at 1.5 CPU/3 GiB, with a read-only
source mount. Every run was bounded to nine minutes and completed below three.
Normalized-required mode was enabled only in private synthetic fixture schemas.
No packages, live control rows, Docker/NVIDIA host configuration or shared GPU
settings were changed. Temporary test inputs follow their fixtures' cleanup;
private database rows/files, source copy and receipts/logs are retained.

`source-verification.json` confirms all ten tested application/test/manifest/schema
file hashes match the final checkout. Changed Python sources parse successfully
and `git diff --check` passed. The Mac boundary guard also passed with nine cases.
All source/data verification receipts and bounded-run logs are saved locally and
on iaia. Only the task-created PostgreSQL container was stopped; its database
files/rows, source copy and logs remain retained.

All pre-existing application/GPU container identities, states and PIDs were
unchanged. The already documented `dentro-database-backup-1` restart count rose
from 79 to 80 while remaining running, with a corresponding PID/start-time change.
No task command targeted that service; the recurring issue was recorded without
investigating or changing it outside scope. `services-before.json`,
`services-after.json` and `service-verification.json` retain the exact comparison.
There were no new unrelated containers and no live service, driver, Docker daemon,
systemd or GPU-clock changes.
