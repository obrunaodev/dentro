# D04 · Official attachment extraction and index

`python -m rebuild.listings.dossier_extraction --limit 50 --seconds 60` enrolls and extracts bounded batches of acquired D03 attachments in PostgreSQL. It uses the configured public object store and verifies the recorded size and digest before opening an attachment. A document row in `ready` has a verified unit count. Each physical PDF page or static HTML attachment then gets its own checkpoint. The command has no browser interface.

The CPU worker stages one attachment at a time under the D03 size limit, reuses the existing Poppler native-word validator, and preserves native layout for retrieval. Pages with no native words are screened for a blank 1,500-pixel grayscale render. Substantial painted images or unavailable native evidence trigger the existing bounded Tesseract OCR path. Mixed pages retain native layout and consider only OCR words outside native word boxes. OCR confidence controls provisional retrieval and confers no literal or fact approval. The image screen uses bounded size estimates and can miss content in small images or in vector drawings on an otherwise readable native page. HTML extraction covers inert UTF-8 source text, skips scripts and style blocks, and has no rendering or subresource fetching.

The database stores the source digest, unit, method and version, text, decision and explicit issue. Only `indexed` units enter the Portuguese full-text index. Consumers validating facts must check `literal_verified` and current source authority. `blank`, unsupported HTML, corrupt documents, interrupted work and unresolved pages retain distinct state or reason codes. Successful pages are skipped on resume, and exhausted page leases do not block adjacent pages. CPU and vision have separate one-worker database slots. The batch timer limits new dispatches, and the underlying subprocesses have fixed deadlines. A Qwen transcript remains an unverified review candidate even if the pinned response is well formed. The CLI leaves vision work pending until a shared GPU admission path for dossier sources is available.

## Isolated verification

The D03 recorded HTTP tape was replayed against the isolated PostgreSQL dataset and S3 store. Independent strict PDF page counts and the D03 origin digests matched the ordered database units exactly. This includes the two 361-page HOB results with attachments above the standalone native adapter's 8 MiB limit. All 1,208 units recorded one CPU claim. A Portuguese query returned matching pages and PostgreSQL used `dentro_iaia_dossier_extraction_search` in a bitmap index scan when sequential scan was disabled for the explaining transaction. [D03 receipts](evidence/dossier-d03/receipt.json) · [D04 per-origin receipts](evidence/dossier-d04/receipt.json)

| Case | PDF pages | HTML units | Indexed | Pending vision review |
| --- | ---: | ---: | ---: | ---: |
| HOB 01/2026 | 1,062 | 0 | 1,056 | 6 |
| CGU 1/2026 | 141 | 5 | 146 | 0 |

The six review pages came from two HOB originals and contained large additional raster content. Each retained its native text, bounded unverified OCR text, candidate and render hashes, engine version and confidence diagnostics. The OCR produced 122–537 words outside native boxes per affected page and 4–27 of those words fell below the retrieval threshold. All six stayed out of the search index and made zero live Qwen calls. The D03 employer-directory and candidate-login gaps remain outside this run.

The regression suite uses real two-column, blank, raster-only, mixed and corrupt PDF inputs. It includes a native subprocess failure followed by successful OCR, a failed second page that recovers without repeating the first, and a last expired lease that cannot commit or acquire another attempt. A local recorded-response HTTP endpoint exercised actual Qwen pixel rendering and routing of an unresolved page. It did not invoke a model.

An alternative was one bulk extraction checkpoint per attachment. A failure or process interruption would force already successful pages to repeat. Bulk image metadata is reused while text commits remain page-specific.

The isolated Docker client used image `sha256:649c8030b78d2cc335e3bdaaedb1fb309e5f2f1a8577006800ea544f309599d1`, one CPU and 650 MiB memory. Its first full regression run encountered Poppler's `Fontconfig error: No writable cache directories` on Helvetica fixtures. A writable temporary font cache in the disposable client resolved those errors. The mixed-page test was also corrected to combine a genuine raster with a separate native text layer.

The first migration run printed `PASS: iaia migrations applied=4 total=147` and the immediate repeat printed `PASS: iaia migrations applied=0 total=147`. The final `qa-d04 /qa/verify-d04.py` replay printed `Ran 41 tests in 14.721s` and `OK`. Its journal is `d04-pinned-output.jsonl` in the isolated QA scratch directory. D03/D04 replay writes rolled back. No services or production data were modified.

## Shared GPU replay

Commit `41a940d` connects the dossier worker to the existing host-wide GPU reservation. The worker scopes the batch by exact PDF digest and page number, recreates the recorded CPU evidence, and dispatches one low-confidence OCR word crop per admitted page. PostgreSQL commits the attempt before dispatch. The reservation covers both startup and teardown of the isolated model. The pinned Qwen profile uses narrow crops because a full page can exceed the literal output limit and contains text already extracted by CPU.

On iaia, an isolated database replay verified all 33 original files and 1,208 units. The worker scoped the live run to the six HOB pages with pending OCR, starting and completing exactly six Qwen requests with zero ambiguous outcomes. Qwen returned five crop transcripts and marked one crop unreadable. Each crop covers a single word from a page with multiple low-confidence OCR words. All six pages remain unresolved and outside the search index. The 1,202 indexed units were unaffected, and the Portuguese search for `concurso` returned 1,145 units before and after. [Per-page vision receipt](evidence/dossier-d04/vision-receipt.json)

The regression suite returned `Ran 55 tests in 23.197s` and `OK`. The temporary GPU runtime was removed and BH Maps was restarted on its original container. An independently scheduled database-backup container also restarted during the observation window. The replay used an isolated PostgreSQL database and did not deploy the worker to a running service.
