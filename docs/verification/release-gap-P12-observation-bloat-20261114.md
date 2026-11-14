# P12 — Observation storage duplication audit

**Restore paused; no full COPY started. Analysis verified; no cleanup or application change.** This audit follows the user's objection to restoring an oversized observations history. Baseline checkout: `bed53ac`. The existing recovery database stayed stopped and its checkpoint was unchanged. Only read-only sessions against the retained, isolated benchmark copy were used.

## Conclusion

There is confirmed avoidable duplication in the archived observations. Treating the problem solely as compression/restore throughput missed an important storage-design problem. **LZ4 makes repeated data cheaper to process; it does not remove the repetition.**

The earlier 100.2 GB measurement is the expanded SQL/text stream for the archive item, not a measured 100.2 GB physical table in the current live database. This audit did not inspect the live database. The sample proves duplication, but does not establish that the entire table is junk or that every retained history event is unnecessary.

## Measured sample

Scope: the first **8,056 observations** in the immutable schema-36 archive, already retained for the restore benchmark. This is a prefix, not a representative random sample. Payload JSON occupies **521,975,226 UTF-8 bytes**; COPY escaping increases the sample stream to 537,899,792 bytes. These are logical text sizes, not PostgreSQL disk-allocation measurements.

| Finding | Measured result |
| --- | --- |
| Exact full-payload duplicates | **4,562 duplicate rows** beyond 3,494 unique payloads; 56.6% of rows |
| Bytes in those repeated full payloads | 34,644,611; approximately 6.6% of payload bytes |
| Page-text occurrences | 76,048 values, containing **380,407,061 bytes** |
| Distinct exact page texts | 14,892 values, containing 112,155,875 bytes |
| Repeated page-text bytes | **268,251,186 bytes**, or **70.5% of sampled page text** |
| Document-digest references | 9,264 occurrences, 2,272 distinct digests |
| Distinct exact publication URLs | 1,044; one URL appears 58 times |
| Largest observation | 8,283,316 payload bytes; documents dominate its contents |

Duplicate whole observations and duplicate page text overlap; **do not add these byte totals**. The page-text figure measures repeated string content, not a tested amount of disk space recoverable by deleting rows. Identical text associated with separate pages, sources or extraction revisions can require separate provenance even when the text itself could be stored once.

This also explains why deleting only exact duplicate observation rows would not fix the whole problem: much of the repeated page text sits inside otherwise different JSON snapshots.

## Large content is not limited to PDFs

Sample page-text totals by document media type:

| Type | Page-text bytes |
| --- | ---: |
| PDF | 269,254,473 |
| HTML | **105,347,332** |
| JSON | 371,690 |
| Missing type | 5,433,566 |

The largest individual text value is an HTML document of 3,092,699 bytes and 43,305 lines, stored as one extracted page. That is not evidence of a giant malformed OCR page. It establishes that observations also retain substantial website content. Whether those websites/sections were relevant to a concurso requires a separate source/record assessment; this audit did not label them irrelevant merely because they were HTML.

Most sampled URLs belong to official publishers/institutions. That is evidence against describing this particular sample as primarily social-media junk, but official origin does not prove concurso relevance. Also, 7,654 assessments were `review`, 146 `excluded`, 122 `confirmed` and 40 `unconfirmed`, with some observations lacking assessments. **`review` is not proof of irrelevance** and must not become an automatic deletion rule.

## Verified write mechanisms

1. **Whole snapshots are stored.** `Repository._persist_source_run` writes `encode_source_record(item)` into `source_observations.payload`, including nested document/page text. `encode_source_record` applies a 32 MiB per-record bound; it does not normalize document content or deduplicate it across observations.
2. **Enriched records bypass ordinary metadata deduplication.** In the current checkout, `_new_observations` retains nonempty documents and explicit retry/progress fields. The regression tests deliberately preserve repeated document evidence. Keeping the evidence may be correct; repeating its full content in each observation is the amplification problem.
3. **The archived compatible writer has an additional historical defect.** In `/home/iaia/dentro-validation/p12-recovery-20261114T182058Z/compat/backend/app/repository.py`, lines 876–894, any derived-field presence marked an item enriched—including an empty `documents` placeholder or an existing `discovery_fingerprint`. That could bypass unchanged-metadata suppression on repeated processing. The observed repetition is consistent with this mechanism; the audit does not attribute every repeated row to this one cause.
4. **Current code has a partial fix, not historical cleanup.** Commit `8932a00` changes empty-document/fingerprint handling and adds regression cases. That source fix does not remove existing archived duplication and does not eliminate full-body duplication for nonempty document/progress snapshots. No claim about its live deployment is made here.
5. **Reassessment can generate another full snapshot.** The archive reassessment and document-attachment paths reconstruct an observation with documents and call `record_source_run`. Provenance/validation revisions must remain distinguishable, but can reference immutable content instead of embedding the same text again.

Verified checkout locations: `backend/app/repository.py` lines 610–795; `backend/app/publication_storage.py`; `backend/app/extraction_jobs.py` around `reassess_archive`; `backend/app/document_links.py` around `_attach_document`; and `backend/tests/test_observation_dedup.py`.

The existing `tools/recover_database.py:compact_observations` is not a solution to these findings: its helper removes exact duplicates from `source_authorities` arrays while intentionally preserving historical document text. It was **not run**. Do not use its name as evidence that page-text duplication has already been addressed.

## Recommended correction before storage cleanup

- Store document/page text once per immutable content/extraction version. Observations retain references, source/run identity and small state changes. Content identity must not donate validation acceptance or source authority across independent origins.
- Coalesce unchanged observations and repeated progress events using explicit evidence/state generations. Preserve real changes, retries, rejected evidence and source-specific provenance; do not deduplicate solely by URL or drop different validation versions.
- Keep heavy diagnostic/history payloads under an explicit retention/archive policy. Distinguish unresolved evidence from repeated unchanged polling; retain compact event records without cloning full PDFs/HTML.
- Only then compact an isolated copy with an explicit observation/reference mapping and before/after proofs for accounts, saved concursos, origin links, page decisions and chat/fact visibility. Preserve original archives. Do not bulk-delete duplicate rows or edit this recovery baseline to manufacture a passing P12 receipt.

The strongest alternative considered is simply resuming with faster compression and deleting exact duplicate rows later. It does not stop new amplification and misses most sampled repeated-text bytes, so it is not a sufficient storage repair. The exact normalized schema, migration and retention rules remain **proposed**, not implemented by this audit.

## Evidence and preserved state

The companion JSON contains the complete aggregate sample analyses, media breakdown, largest-record field sizes, uncapped exact-text hash counts, compatible-writer hash and private proof hashes. No raw document text, complete URLs or account values were written to the report. Analysis source/logs remain under `/home/iaia/dentro-validation/p12-observation-audit-20261114T211748Z` and `/Users/bruno/.local/state/dentro/p12-observation-audit-20261114T211748Z`.

Both read-only analyses passed; neither encountered invalid JSON or capped its exact-string identity tracking. The retained benchmark database was returned to its stopped state, exit 0. No external container state/configuration differences were observed in either analysis window. The recovery target remained stopped, with **132 tables / 179 post-data objects** and checkpoint SHA-256 `18c4df8e700c9074776a7c309f40661f5e6f68daf4f278557e815d777d040444` unchanged. No COPY, SQL cleanup, application modification, deployment, GPU use or change to another draft occurred. P12 remains incomplete and on hold.
