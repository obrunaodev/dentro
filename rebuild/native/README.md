# Preparatory native page adapter

This module produces native-text candidates only. It does not accept extraction results, persist pages, own leases, decide facts or publish catalog records. D2 integration remains owned by the extraction developer and depends on D1 acceptance.

The frozen API is `rebuild.native.adapter.extract_page(raw_pdf: bytes, one_based_page: int) -> dict`. It returns format version 1, the exact input SHA-256, requested one-based page and document page count, page width/height in PDF points, the actual `pdftotext` version, and words in Poppler `-bbox-layout` XML order. Each word has a zero-based `order`, exact text and `[xMin,yMin,xMax,yMax]` in points from the upper-left page origin. This order is the tool's deterministic output, not a claim that every complex layout has the correct human reading order.

`state: native_candidate` means words and geometry are available for later validation. It never means accepted or ready. A scan with no native words returns `state: unresolved`, empty words and `native_text_empty`; no OCR or invented text runs. Coordinates outside the page remain unchanged with an explicit issue and unresolved state. Malformed input/output, missing tools, warnings and exhausted process bounds raise `NativeExtractionError`, a `ValueError` subclass.

Limits are 8 MiB input, 2,000 document pages, 8 MiB XML/candidate JSON, 100,000 words, 64 KiB tool metadata/stderr and a shared 30-second native process deadline. Output pipes are drained with byte limits; timeouts kill only the spawned process group. Input bytes occupy a disposable temporary directory removed on success or failure. Sources must start with `%PDF-` and have `%%EOF` within their last 1,024 bytes; repaired/truncated and warning-producing files remain unsupported rather than silently accepted. The caller still owns its container CPU/memory/process envelope. No network, GPU, library installation, model download or Docling conversion is used.

The actual cached CPU image is `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`; inspected Poppler version is 25.03.0. Tests use the existing synthetic `tests/fixtures/collectors/mg_two_pages.pdf` (1,880 bytes; SHA-256 `7574961f53843c7927968a4498c3e9c981dd2a7686f4340013ca55d751ffdd3f`) and image-only `scanned_official_act.pdf` (206,549 bytes; SHA-256 `05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`). Expected page text and boxes live only in tests; fixture paths and expected strings are not runtime acquisition inputs.

Run from the repository root inside that already cached CPU runtime:

```sh
python -B -m unittest rebuild.native.test_adapter -v
```

Tests request the real two pages in reverse order and repeat one result, preserve exact page/hash/geometry, return an unresolved scan, reject malformed/truncated PDFs and invalid pages, and enforce actual child-process output/time limits. No SQL, API, storage or lease module is imported.

Strongest alternative considered: pypdf's plain text alone. Rejected for this adapter because D2 needs stable page geometry and word coordinates, while Poppler's bounded page output supplies those without a new dependency. Table interpretation and selective layout/OCR remain D3 work.
