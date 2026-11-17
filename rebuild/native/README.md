# Preparatory native page adapter

This module produces native-text candidates only. It does not accept extraction results, persist pages, own leases, decide facts or publish catalog records. D2 integration remains owned by the extraction developer and depends on D1 acceptance.

The frozen API is `rebuild.native.adapter.extract_page(raw_pdf: bytes, one_based_page: int) -> dict`. It returns format version 1, the exact input SHA-256, requested one-based page and document page count, page width/height in PDF points, the actual `pdftotext` version, and words in Poppler `-bbox-layout` XML order. Each word has a zero-based `order`, exact text and `[xMin,yMin,xMax,yMax]` in points from the upper-left page origin. This order is the tool's deterministic output, not a claim that every complex layout has the correct human reading order.

`inspect_document(raw_pdf: bytes)` exposes only `document_sha256`, validated `page_count` and the same native method/version, using the same input and process bounds. The D2 owner requested this metadata boundary to enumerate page work before extraction, allowing page 2 to finish before page 1. It makes no acceptance decision and creates no leases itself.

`state: native_candidate` means words and geometry are available for later validation. It never means accepted or ready. A scan with no native words returns `state: unresolved`, empty words and `native_text_empty`; no OCR or invented text runs. Coordinates outside the page remain unchanged with an explicit issue and unresolved state. Malformed input/output, missing tools, warnings and exhausted process bounds raise `NativeExtractionError`, a `ValueError` subclass.

Limits are 8 MiB input, 2,000 document pages, 8 MiB XML/candidate JSON, 100,000 words, 64 KiB tool metadata/stderr and a shared 30-second native process deadline. Output pipes are drained with byte limits; timeouts kill only the spawned process group. Input bytes occupy a disposable temporary directory removed on success or failure. Sources must start with `%PDF-` and have `%%EOF` within their last 1,024 bytes; repaired/truncated and warning-producing files remain unsupported rather than silently accepted. The caller still owns its container CPU/memory/process envelope. No network, GPU, library installation, model download or Docling conversion is used.

The actual cached CPU image is `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`; inspected Poppler version is 25.03.0. Tests use the existing synthetic `tests/fixtures/collectors/mg_two_pages.pdf` (1,880 bytes; SHA-256 `7574961f53843c7927968a4498c3e9c981dd2a7686f4340013ca55d751ffdd3f`) and image-only `scanned_official_act.pdf` (206,549 bytes; SHA-256 `05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`). Expected page text and boxes live only in tests; fixture paths and expected strings are not runtime acquisition inputs.

Run from the repository root inside that already cached CPU runtime:

```sh
python -B -m unittest rebuild.native.test_adapter -v
```

Tests request the real two pages in reverse order and repeat one result, preserve exact page/hash/geometry, return an unresolved scan, reject malformed/truncated PDFs and invalid pages, and enforce actual child-process output/time limits. No SQL, API, storage or lease module is imported.

Strongest alternative considered: pypdf's plain text alone. Rejected for this adapter because D2 needs stable page geometry and word coordinates, while Poppler's bounded page output supplies those without a new dependency. Table interpretation and selective layout/OCR remain D3 work.

## Preparatory OCR I/O

`inspect_ocr()` is a metadata-only boundary for cache identity. It returns `tool_versions`, the fixed `configuration`, configured-order `selected_languages`, sorted validated `available_languages`, and selected `traineddata` entries containing only language, byte count and SHA-256. `traineddata_manifest_sha256` hashes that canonical ordered list. The actual default tessdata directory comes from bounded `tesseract --list-langs` output; missing/ambiguous languages, nonlocal/symlink files or files over 64 MiB fail. Inspection has a 15-second deadline and reads no PDF, performs no OCR, and grants no literal/fact approval. Absolute traineddata paths are not persisted in the profile.

`rebuild.native.ocr.ocr_page(raw_pdf, one_based_page, crop=None)` produces OCR candidates only. The optional crop is a tuple `(x0,y0,x1,y1)` in PDF points from the full page's upper-left origin. It must lie strictly inside the page with positive area. The adapter renders the requested page at 200 dpi using Poppler, expands the crop outward to whole pixels, and uses Tesseract `por+eng`, page segmentation mode 3, to obtain word TSV. Native-good bypass and the decision to use OCR belong to later orchestration; this function always performs the requested OCR.

Output retains exact document/page identity, a SHA-256 of the actual cropped PNG fed to Tesseract, actual Poppler/Tesseract/Pillow versions, configuration, requested crop, actual pixel-aligned crop and raster dimensions. The raster must match `ceil(points * 200 / 72)` on each axis, allowing at most one pixel because pdfinfo rounds its printed point dimensions before the ceiling operation; a larger mismatch fails before OCR. Word boxes are translated through the crop offset using the actual configured scale of `72/200` PDF points per pixel and rounded to six decimals. The final padded edge pixel must not stretch every word's coordinates. Actual pixel-aligned crops may extend less than one pixel beyond a page edge; any word box outside the reported page dimensions receives an explicit unresolved issue. Engine confidence is retained as reported, including its missing-confidence marker; it is not accuracy or an acceptance score. States are `ocr_candidate` or `unresolved`, with no accepted/ready decision. Empty OCR text remains unresolved.

The staged geometry contract supports zero-rotation pages whose MediaBox and CropBox agree and start at `(0,0)`; unsupported page boxes/rotation fail explicitly. No silent coordinate transformation or clipping is invented. In addition to the native input/page bounds, OCR permits at most 20 million rendered pixels, 16 MiB PNG/candidate JSON, 8 MiB TSV, 100,000 words and a shared 45-second process deadline. The existing bounded process helper limits stdout/stderr and kills only its spawned process group on failure. Temporary PDF/PNG files are removed on success or failure. No network, GPU, model download, new dependency, SQL, lease, storage or acceptance orchestration is used.

Run actual CPU regressions in the same cached image:

```sh
python -B -m unittest rebuild.native.test_adapter rebuild.native.test_ocr -v
```

The retained image-only official-act fixture verifies actual OCR, exact input identity, crop expansion and full-page coordinate mapping. Other tests cover invalid crops/pages/PDFs, missing tools, malformed TSV, crop offsets and unsupported word geometry. Expected strings and fixture paths remain test-only inputs. This preparation is not D3 acceptance and does not qualify dense-table interpretation or source completeness.
