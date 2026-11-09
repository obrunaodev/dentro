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

A separately named replacement physical backup was started, without modifying
the first copy. It must pass both manifest verification and an offline page
checksum check before it is used for an isolated migration audit. C12 production
acceptance remains open until the actual validator and canary succeed.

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
