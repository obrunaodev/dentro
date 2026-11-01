# Progressive evidence publication

Release 2 requires database recovery and verification from Release 1 first.
`DENTRO_PROGRESSIVE_PUBLICATION=1` enables classification from accepted PDF pages;
the PDF quality policy is unchanged. `ready_for_publication` still means the entire
PDF passed validation. `validated_publication_evidence` is a separate admission path
that removes unaccepted pages before classification, lifecycle extraction or support.
A canonical progressive cache cannot merge unvalidated legacy pages back into chat.

A partially extracted opening notice needs its accepted first page, an edital identity
and issuing institution, IT vacancy context, employment regime, selection type,
required geography/workplace evidence and unambiguous registration dates. Missing
required facts stay unpublished. Salary and banca details remain unknown unless
supported; their absence does not block otherwise complete required evidence.
Identity-bound annexes can supply accepted supporting evidence. Similar exams and
unassociated/unofficial documents cannot complete a publication.

An authorization row retains its existing unconfirmed-IT behavior. The new partial
PDF path is deliberately stricter about identity and dates than simply displaying
any readable page. Full extraction remains necessary for declaring full document
coverage; a published concurso does not imply every PDF page was read.

Classification runs per official PDF URL, retaining the originating listing as
`listing_url`. A multi-concurso listing cannot collapse every collected edital into
one catalog identity. Other documents supply support only after their edital and
issuer relationship is verified. Existing canonical notice deduplication remains.

`document_fact_requests` coalesces accepted-text revisions. Page completion commits
its desired revision and classification queue handoff transactionally. A newer
revision arriving during classification remains dirty for the scheduler to dispatch
again. Failed classifier jobs retain bounded retry accounting. A leased seed job
backfills existing accepted archives after the assessment-policy upgrade without
repeating extraction. Reclassification markers include the evidence revision, so
an earlier partial assessment cannot suppress later verified facts.

`details.field_evidence` records field-specific page/source references, and
`details.processing_coverage` distinguishes partial from complete extraction. The
browser's concurso details and official-document library show page counts; failed
extraction is described as recovery pending rather than still running. Chat receives
accepted canonical pages and explicitly distinguishes unavailable text from a fact
that does not exist anywhere in the edital. These features are visible in the local
frontend; no Oracle deployment is implied.

A typed `VisionOutputLimit` changes the next retry from a full page to two vertical
regions, then at most four. Poppler renders overlapping regions directly from the
original PDF, preserving rotation and original page citations. Requests still use
at most two images per gateway batch and the existing shared GPU admission policy.
Every region must finish, and the assembled page still needs independent OCR and
numeric corroboration. Uncertain results remain rejected; attempts are bounded and
original files are retained. Splitting does not promise to recover every damaged PDF.

`tools/retry_truncated_vision.py` previews idle legacy full-page output-limit jobs.
Applying requires a private receipt, preserves old job records there, changes them
to regional extraction, and leaves running, cancelled and unrelated failures alone.
It does not automatically reset every failed document.

Deploy matching scheduler, extraction, OCR, vision, publication and API code before
enabling the flag. Preserve current snapshots, originals and evidence checkpoints.
For rollback, disable the flag and restore the prior images; partial catalog records
must be reassessed or withheld by their coverage before reverting publication policy.
Do not erase accepted pages or reset the extraction-quality policy.

The strongest alternative is waiting for every page before publishing. It is simpler,
but an unreadable unrelated page blocks already verified required facts. The separate
field-admission path retains strict required evidence while allowing useful progress.
