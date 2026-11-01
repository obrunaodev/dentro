# Database recovery and backups

Pause Dentro's writing workers before recovery. Keep the API reading its last catalog
snapshot; put the old database in read-only mode to prevent user mutations during
cutover. Save container states, image/configuration settings and table counts in a
private maintenance directory. Do not restart Docker, change NVIDIA configuration,
or start other projects' stopped containers.

Take a physical backup with `pg_basebackup`, including streamed WAL and a SHA-256
manifest, and run `pg_verifybackup`. Preserve this backup unchanged. A matching
manifest establishes copy integrity, not the readability of stored document values.
Restore the physical copy into an isolated PostgreSQL container for investigation.
See PostgreSQL's [base backup](https://www.postgresql.org/docs/16/app-pgbasebackup.html)
and [verification](https://www.postgresql.org/docs/16/app-pgverifybackup.html) documentation.

`tools/database_integrity.py` locates unreadable text rows by bisecting server-side
reads. It performs SELECTs only and saves a private receipt. Structural `amcheck`
results alone are insufficient: the observed compressed-value failure was detected
by reading the text even though a heap/TOAST structural check returned no errors.

For a damaged publication, recover its URL from independent retained provenance or
an intact index in the isolated copy. Find an earlier readable observation of the
same source and exact URL. `tools/recover_database.py replace-observation` requires
an explicit recovery host, damaged/replacement IDs, expected URL and a new receipt.
It retains the damaged row's ID and source-run relationship and adds recovery
provenance. The original damaged bytes remain in the preserved physical backup.
Never replace an unreadable user profile or private study document with guessed data.

The crawler's discovery resume previously appended authority proofs already present
in the saved cursor. Repeated resumes multiplied these arrays inside observations,
documents and cursors. `merge_authorities` makes that merge idempotent. Recovery
compaction removes only exact duplicates, retaining distinct evidence and all text.
`compact --after-id` resumes a recovery scan with a new receipt. Existing large
historical records are preserved; new indexed metadata is limited to 32 MiB with an
explicit error rather than allowing unbounded PostgreSQL JSONB index expansion.

After recovery, produce a custom-format logical dump and restore it into a fresh
cluster initialized with `--data-checksums`. Compare every public table's row count
and primary identities, account/preferences, retained document versions and catalog
state. Read text values, check JSON expressions, and run `pg_amcheck --heapallindexed`.
Stop the isolated restored server cleanly and verify its page checksums before
attaching the new volume to the production database service.

`DENTRO_POSTGRES_VOLUME` selects the verified volume without deleting the old one.
Keep the old volume, physical backup and recovery receipts for rollback. Switch only
while writers are paused; after admitting new writes, rolling back to the old volume
would lose those writes and requires a reconciliation procedure.

The `maintenance` Compose profile adds `database-backup`. It uses the existing
PostgreSQL image, a read-only database session, a one-CPU/256-MiB limit, and no Docker
socket or GPU access. Initialize its backup volume with the image's postgres UID
before starting it. Every 24 hours it runs structural checks, writes a custom-format
dump, checks its archive listing, and saves a SHA-256 digest. Incomplete dumps retain
`.partial`; only a completed archive updates `last-success`. The health check fails
when no backup has completed within 48 hours. Existing backups are never deleted;
new backups stop when less than 20 GiB is free.

An archive listing is not a restore test. Record an actual isolated restore and data
comparison for the release and repeat after schema/backup changes. These backups are
on the same NVMe, so they protect recovery from logical mistakes but not loss of that
drive. Off-machine backup requires a separately configured destination; none is implied.

An in-place repair was rejected because it would modify the only running copy before
recovery was verified. Page checksums help detect subsequent page damage but neither
repair existing corruption nor prove that RAM and storage hardware are fault-free.
