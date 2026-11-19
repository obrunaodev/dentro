# D03 · Official attachment inventory and acquisition

The backend worker starts an observation from the exact current D02 proof. It enumerates the Cebraspe attachment arrays or the seven IBGP attachment tabs and retains a checkpoint for each visited page. The parent-reference checkpoint records the approved gazette, opening and any qualified directory or appointment in the D02 proof. The worker follows an IBGP pagination link only when its target advances the page number within the same event and tab. Origin rows keep the listed date, or null when the source supplies no usable date.

Run one step with `python -m rebuild.listings.dossier_inventory --artifacts DIRECTORY`. Use a durable artifact directory for the retained manifest bodies. Add `--contest UUID` to limit work to one verified contest or `--interval SECONDS` for polling. A terminal observation can be rescanned using `--contest UUID --reobserve`, followed by ordinary worker steps. The queue retains older observations and gives different versions at the same URL separate origin evidence. All origins with the same SHA-256 refer to one object. The new tables and worker have no browser interface.

One step commits a manifest checkpoint or attempts up to five attachments. It verifies the current approval and lease at commit. The evidence store accepts complete PDFs of up to 20 MiB and HTML of up to 2 MiB from qualified attachment rows. It stores HTML as opaque bytes. Per-attempt receipts distinguish interrupted, denied and invalid downloads. A partial observation has a coverage gap or an unavailable attachment.

## Isolated verification

The worker replayed retained official HTTP responses on the isolated D01 PostgreSQL dataset. The two D02 proofs resolved from the exact approved rows and the network tape. The QA comparison independently matched the URL, listing date and SHA-256 of every acquired origin. A separate process read back all 33 objects from the isolated S3 bucket and matched the expected sizes and digests. The approval and inventory writes rolled back. No services or production data were modified. [D02 verification](dossier-d02.md) · [Origin receipts](evidence/dossier-d03/receipt.json)

| Case | Organizer manifest coverage | Acquired | Remaining gap |
| --- | --- | --- | --- |
| HOB 01/2026 | Seven IBGP tabs, including four explicitly empty tabs | 23 PDFs, including two larger than 8 MiB | The separate PBH employer attachment table returned HTTP 403 on the verification network. The nine previously observed employer origins remain unverified by this worker. |
| CGU 1/2026 | Cebraspe edital and gabarito arrays, including the empty gabarito array | 5 PDFs and 5 HTML files | The linked candidate login is recorded as an unsupported scope. |

The official manifests ended on their first page. Regression fixtures verified a persisted second-page cursor, a denied tab, cross-event redirects, an HTML response to a PDF request, interrupted transfer recovery, undated exact event attachments, digest reuse across two URLs, changed bytes under one URL and generation fencing. A single transaction for the whole event would simplify the data model. A late interruption would force earlier transfers to repeat, so the worker checkpoints the manifest and each bounded acquisition batch.

The first isolated migration run returned `PASS: iaia migrations applied=6 total=143`, including two preceding D02 migrations. The immediate repeat returned `PASS: iaia migrations applied=0 total=143`. The final focused D02, D03, storage and spool suites returned `Ran 23 tests in 0.366s` and `OK`.
