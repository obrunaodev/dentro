# V12 durable database copy — 13 November 2026

Started 12:31:31 UTC; hard deadline 13:16:31 UTC. Task-owned work has an earlier automatic cleanup deadline of 13:14:31 UTC. Branch `codex/v12-durable-copy-20261113` starts at `ff173d9`, including the tested legacy-PDF selector. The original working tree and other drafts are excluded from the source archive and remain untouched.

## Storage and service boundary

The original November 12 V12 and repaired-baseline paths are absent. Stopped container metadata still points to those absent bind mounts. No attempt started those containers or initialized an empty replacement. The earlier saved receipts remain historical evidence; none is reused to certify a different physical database.

A fresh physical snapshot completed below `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z`, outside temporary storage. It used the live database's exact existing PostgreSQL image and existing backup credentials. The backup was limited to one CPU, 512 MiB RAM and 80 MiB/s. It created no persistent replication slot or application data/configuration changes. Current live writes remain in the original volume; this task never restores a database over them.

The task saves the original service inventory, source package, private credentials, working database, partial duplicate, logs and checkpoint in that durable directory. The working PostgreSQL server is restricted to four CPU cores and 4 GiB RAM, on an internal Docker network without published ports or application workers. No GPU devices or inference work are requested. Shared services are neither stopped nor reconfigured.

Private local evidence is retained under `/Users/bruno/.local/state/dentro/v12-fresh-20261113T123131Z`. Credentials and database/publication bodies are not committed.

## Recovery rules

The completed backup passed `pg_verifybackup`, including manifest and recovery-log checks. Its output was `backup successfully verified`; exit 0 took 155.849 seconds. A host-side manifest permission check initially paused verification; the corrected read-only-container check resumed the completed backup without repeating it.

An attempted second full copy reached its five-minute budget with only a fraction copied. The verified backup itself was therefore promoted to the disposable working database by renaming its directory, retaining the partial duplicate separately. This avoids another full 37 GiB copy and never aliases or changes the live volume. The original manifest is saved as provenance, but **there is no retained pristine physical snapshot of this new baseline**: the promoted backup is now the mutable test database. It must not be described as immutable or as a production rollback backup. File-presence checks execute through a read-only container so host-user permissions cannot be confused with missing files.

The previously damaged page was checked against retained, independently verified byte evidence and already matched SHA-256 `ae997ec64efc3d07d4d33442ae7324f3265d935d9d04c7b6c9d32475a7737c37`. **No data-page repair or observation substitution was performed.** This does not prove the entire database healthy or establish why the earlier snapshot differed.

The previously damaged publication URL index is checked before rebuilding. Only an actual `XX001`/`XX002` corruption result permits a normal index rebuild on the isolated working copy. Other errors fail the stage. The index OID and SQL definition must be preserved. This is operational recovery of a known database index, not a location-specific crawler rule.

Release eligibility still requires complete supported-relation checks with heap-to-index coverage, forced stored-value reads, preserved baseline row counts and private-data fingerprints, clean shutdown and physical checksums. Only after those pass may a fresh integrity marker permit V12 to run with this copy's actual baseline schema. Neither a started check nor an old successful receipt qualifies a new copy.

The strongest alternative was to restore an older successful logical backup. It was rejected as the baseline for this task because it would omit subsequent data and would not validate an upgrade of a current snapshot. No old database is substituted for the live volume.

## Results

The fresh server replayed its recovery logs and reached schema 36. Baseline capture passed in 30.729 seconds: 133 application tables, 4,314,966 observations, 4,536,389 jobs, and seven private-data fingerprint groups. These counts belong to the new snapshot; the November 12 receipt is not reused.

A targeted structural check reproduced the publication-URL index fault: `posting list contains misplaced TID in index "source_observation_url"`. A normal rebuild runs only against the isolated database. Final repair status and the remaining gate list are recorded below from the stopped checkpoint.

The corrected legacy selector also ran successfully on the actual schema-36 copy, without V2 seeding or schema initialization. It selected page 1 of document `0000f8bc9c6d2c0bf7767c0ca4e77b7d9230dd2ddf7e9489f653f2d72410afd8`. Exact retained bytes were verified. An initial preflight import failed because the private `PYTHONPATH` omitted `/work/backend/tests`; correcting only the test environment resolved that import.

The independent native-quality preflight then returned **`rejected / substantial_image_content`**. This is a proposal, not an authoritative decision; no text was accepted or published. It exposes another verification-runner assumption: `validation_rehearsal()` expects the chosen PDF's fresh native extraction to be accepted, while metadata/byte eligibility alone does not guarantee native readability. Do not weaken the validator or fabricate a convenient V2 record. Before claiming V12 complete, dynamically select a demonstrably native-readable canary within an explicit budget, or exercise the existing CPU layout/OCR fallback, while retaining and testing rejected evidence. No GPU/model fallback was started.

This task does not certify a recovered database or completed V12 rehearsal until the outstanding checks have actual successful results.

## Stopped checkpoint and continuation

The index rebuild **passed** in 418.106 seconds (426.133 seconds including the diagnostic/container stage). Its OID remained 212756 and its definition was unchanged; its physical filenode changed from 212756 to 5921654. The PostgreSQL copy shut down cleanly, exited 0, and its log confirms `database system is shut down`. All task containers are stopped. The durable working database is `/home/iaia/dentro-validation/v12-fresh-20261113T123131Z/working`; do not repeat the full backup or duplicate-copy attempt.

Full heap-to-index coverage and stored-value reads did not complete before cleanup. Their container exits were 1 and 137; the coverage log records cancellation requests, and the database log records user-requested cancellations. These are not successful integrity results or evidence of another corruption finding. The final preservation attempt could not resolve the stopped database's network alias; it did **not** establish a data mismatch. Preservation comparison therefore also remains unverified.

No offline physical checksum pass, upgrade, authoritative page validation, catalog rollback or full V12 rehearsal completed on this new copy. No eligibility marker was issued. Baseline schema remains 36. The stopped copy is a durable continuation point, not a release-ready or production rollback database.

The next bounded task should start only `dentro-v12-fresh-20261113-postgres`, on its existing internal network and existing working directory. First repeat the baseline/private-fingerprint comparison against `proof/before.json`. Complete stored-value reads and supported-relation coverage; separating the two expensive publication expression indexes into individually recorded successful checks can preserve completed coverage without treating started messages as completion. Then stop cleanly and run offline physical checksums. Use a new eligible marker only after actual successful results. Handle the image-heavy canary through tested CPU fallback or bounded native-readable witness selection, preserving rejected evidence, before attempting the complete V12 workflow. Do not blindly rerun the initial preparation controller: the backup directory was deliberately promoted and the current layout differs from initial preparation.

The existing service inventory comparison found no state/PID changes except the already-restarting daily backup container (restart count 62 to 63). This task issued no commands to that service. Cisca, BH Maps, the live database and other existing containers retained their observed states/PIDs. No GPU, application source, deployment, shared runtime or unrelated draft was changed.

Private evidence, including the checkpoint, baseline, repair result, preflight failures/successes and shutdown/service comparison logs, is retained on the server and copied into the local durable evidence directory. The original backup manifest remains privately on the server; the host-readable evidence archive excludes that root-protected file. The database and manifest are not copied into Git.
