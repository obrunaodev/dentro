# D3 CPU runtime preflight · 2026-11-17

This is verified runtime preparation, not D3 acceptance or deployment. The
existing approved CPU image contains Poppler 25.03.0, Tesseract 5.5.0 with
Portuguese/English data, Docling 2.145.0, pypdf 6.21.4 and Pillow 13.0.0.
Its exact image ID is
`sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`.

The candidate-only `rebuild.native.layout.layout_page` boundary is now
implemented. Its five tests include one actual offline conversion; the author
recorded `Ran 5 tests in 39.883s` / `OK`, and the independent parent rerun
recorded `Ran 5 tests in 37.921s` / `OK`. The adapter validates the supplied model
manifest, bounds its process/output, retains structured cells and coordinate
origins, and maps the isolated page's provenance back to the original PDF page.
It returns no approved text or facts. A requested crop retains full-page context
with an explicit unresolved flag rather than pretending only the crop was read.

The image had no `/models` content. A read-only inventory of iaia located the
existing approved layout/table cache in the previous V12 rehearsal. Only the
layout and table directories were copied to the new external candidate cache,
without changing iaia's files or services. All eight required weight/config
files match their source SHA-256 values; the [machine receipt](evidence/d3-cpu-readiness-20261117.json)
contains those hashes. Two inaccessible Hugging Face cache-index files caused
rsync exit 23; they are not model inputs, were not retried and did not prevent
offline execution. No package, new model or GPU workload was introduced.

A new read-only container ran with no network, one CPU, 2 GiB memory, 256 MiB
temporary storage, dropped capabilities and offline Hugging Face settings.
The converter processed an extracted copy of page 2 of the retained official
EMATER PDF with OCR disabled and table structure enabled. Its output was:

```text
status: success
elapsed: 41.407 seconds
peak process RSS: 1116296 KiB
tables: 1
markdown characters: 13893
```

The table candidate places `Analista de Sistemas I`, Belo Horizonte and
`R$ 5.516,72` together in row 15. This observation is not a validated salary
fact. Native extraction also contains an accounting role near the end of the
page that was not found as a separate Docling table row. Native text is roughly
3,067 characters, so the much larger Markdown output cannot be treated as
proof of more complete extraction. Merged-cell repetition and omitted row
association remain validation concerns.

D3 must retain native evidence, validate individual recovered regions and keep
unresolved associations pending. A successful converter exit cannot approve a
whole page or replace accepted native spans. Selective escalation, scan and
split-header handling, retained candidates, integrated PostgreSQL decisions and
unchanged replay remain unimplemented/unverified at this preflight checkpoint.

The stronger alternative was downloading a fresh default model cache. It was
rejected because the existing approved artifacts could be hash-verified and
used offline without changing runtime dependencies or shared services.
