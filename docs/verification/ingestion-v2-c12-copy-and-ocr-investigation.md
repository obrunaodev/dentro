# C12 copy and dense-page investigation

## Database copy

The first production physical backup passed `pg_verifybackup`, which verifies
the backup against its manifest. The subsequent isolated migration audit failed
while reading `worker_jobs`: PostgreSQL reported an invalid page at block 83418
of relation 93037 and a page-checksum mismatch. The backup-manifest result must
not be interpreted as a successful PostgreSQL page-checksum audit.

A read-only sequential count of the live `worker_jobs` table completed, and a
read-only query of the corresponding live block range also succeeded. These
checks do not establish the integrity of the entire live database or identify
why the copied page was invalid. The migration ran only on the copy. Do not use
the first copy as a successful C12 acceptance or deploy from this result.

A separately named replacement backup passed `pg_verifybackup`. After recovery
and a clean shutdown of its isolated PostgreSQL container, `pg_checksums` found
zero bad checksums in 4,160,363 blocks. Its isolated additive migration reached
the canary, which failed before the actual workflow: the synthetic fixture
assumed the registry was empty and did not insert its test source. The fixture
now explicitly merges its source without replacing existing records; its
regression and migration tests passed. A fresh copy is required to repeat the
whole validation from the original pre-migration state. C12 production
acceptance remains open until the actual validator and canary succeed.

A diagnostic replay on the already-mutated isolated copy uncovered a second
canary setup error: the validator constructed its PostgreSQL repository with an
empty connection string, which the independent CPU supervisor rejects. The
validator now supplies a nonempty loopback connection string, while credentials
remain in its private environment. A regression checks the supervisor's locator
contract. This diagnostic replay bypassed already-created test route epochs and
is not an acceptance run.

At the phase checkpoint, a new pre-migration backup completed successfully in
container `dentro-c12-final-backup`, at
`/tmp/dentro-c12-production-20261108/physical-final` on the bare metal. It has
not yet passed `pg_verifybackup` or `pg_checksums` and must not be marked
verified. To resume, verify its manifest, recover and cleanly stop an isolated
PostgreSQL copy, verify all page checksums offline, create a private marker
recording both checks, then run the committed validator on that copy. The
candidate files are at `/tmp/dentro-c12-final-20261108`; the private connection
environment remains in `/tmp/dentro-c12-production-20261108/physical.env`.
The prior diagnostic copy and original failed copy are stopped and retained.

## Dense Diário page

On one real Diário page, a manually split GLM-OCR experiment plus a Qwen
fallback recovered a missing footer identifier, but matched only 60 of 79
distinct numeric strings in the native PDF text. It also produced 18 distinct
numeric strings absent from that reference. Disagreement is not proof that
either extractor is wrong. One GLM region reached the output limit even after
an additional split. These manual crop coordinates are test inputs, not an
implementation suitable for other pages.

The existing CPU Docling extractor, on the same page, matched 78 of those 79
distinct numeric strings and approximately 92.04% of distinct reference words;
two of its numeric strings did not occur in the reference. The reference is
the PDF's own text layer, not a manually verified transcription. A single
page cannot establish production accuracy or the behavior on scans. These
observations do not justify accepting unverified extraction or enabling a new
GLM/Qwen pipeline in production.

The alternative of accepting cropped OCR because it recovers the footer was
rejected: the remaining numeric disagreements could affect concurso facts.
Any new layout-aware fallback must detect incomplete output, retain evidence,
and pass representative independently checked documents before activation.
