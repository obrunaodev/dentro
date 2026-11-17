# D3.4a image-placement primitive

Implemented and tested locally on 2026-11-17. This is a preparatory CPU-only Python boundary, not full mixed-page acceptance. It has no database, lease, repair/header integration, browser interface, model inference or deployment. The D3 owner retains later orchestration and acceptance.

`rebuild.native.images.inspect_images(raw_pdf, page)` returns exact document/page identity, original page dimensions, actual Poppler/pypdf versions, configuration, image placements and explicit gaps. Each placement has a stable ordinal, actual resolvable PDF object reference or explicit unresolved reference, original upper-left point rectangle, source raster dimensions, actual extracted-image SHA-256/byte count and issues. Poppler 25.03.0 `pdftohtml -xml -noroundcoord -zoom 1` supplies real image placement; its integer page dimensions are not used for geometry. `pdfinfo` supplies validated page dimensions. A bounded pypdf 6.21.4 subprocess cross-checks top-level image transforms and clipping. Native coordinates are not rescaled; a difference up to 0.001 point accommodates pdfinfo's printed rounding.

The actual pinned build's XML `-dataurls` mode returned empty image data URLs. Nonempty-byte validation rejected that mode; the implementation instead reads actual extracted PNG/JPEG assets from its private temporary directory. Paths are validated as bounded local nonsymlink files and never enter returned provenance. A kernel file-size limit applies before Poppler runs. No empty or fabricated image digest is accepted.

`plan_image_regions(native, images, requests)` binds exact document/page, complete native-candidate digest, image-candidate digest, placement and requested crop. Requests contain only `request_id`, placement ordinal and PDF-point crop; they contain no OCR hypothesis or expected literal. Exact placement/crop aliases coalesce before job/pixel budgets and OCR, retaining `alias_of` references and one physical candidate payload with alias IDs; independent later crops keep their budget. Alias status follows an underlying boundary failure. There is no native-empty-to-image inference and no automatic work merely because an image lacks native words. Unrequested images remain explicitly listed as unrequested; their content/relevance is unresolved. Clipping, nested forms, skew/rotation, overflow, ambiguous placement mapping and overlapping images remain pending. A top-level and nested same-box image cannot both borrow one top-level object reference. Any native word intersecting the actual outward-rounded 200-dpi crop blocks OCR, even when the logical requested rectangle stops short of that word. Native evidence is not changed.

`recover_image_regions(raw_pdf, native, images, requests)` invokes existing `ocr_page` only for eligible explicitly requested crops and returns ordinary OCR candidates. It grants no literal, row, page or fact approval. Its plan retains per-region reasons and unresolved vector/other-content scope. Region/pixel/time exhaustion leaves requests pending while independent eligible requests can proceed.

Bounds are the existing 8-MiB PDF/2,000-page/native-geometry envelope, 32 placements/requests, 2 MiB per extracted image, 3 MiB aggregate image bytes, 4 MiB XML, 64 KiB object metadata, 20 million pixels per source image and a shared 30-second inspection deadline. The narrow object guard permits at most 8 MiB decoded content and 100,000 operators; unsupported forms/inline images remain explicit. Planning permits two OCR jobs and two million rounded pixels per crop/four million total. Recovery has a 90-second budget and starts no existing 45-second OCR operation unless that time remains. The caller still supplies the isolated CPU/memory/tmpfs envelope.

Actual retained observations:

- EMATER page 2, SHA-256 `c9780f72c31b4ee1d4cd2ecfca65fb0bc24326eacdd3801b69946cb5d70ae193`, has 457 native words and two embedded FUNDEP/EMATER logos. Their actual object references are 11/0 and 13/0; Poppler placements agree with the source image matrices. They remain unrequested/pending and invoke no OCR.
- `scanned_official_act.pdf`, SHA-256 `05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`, has no native words or font/text operators. Its body is vector outlines, with 1,158 fills and 19,686 curve operations; its only two embedded images are VLibras accessibility assets. One extends outside the page. The producer preserves vector uncertainty and never invents a body bitmap.
- A clearly synthetic mixed fixture combines a real bitmap paragraph and the retained neutral PDF's native heading. Actual OCR recovers the requested bitmap crop while all six native words remain unchanged. Clipped, nested and overlapping variants remain pending. A retained visual-check copy is `/tmp/dentro-d34-image-preflight-20261117/synthetic-mixed.pdf`, 12,053 bytes, SHA-256 `23536305bc2a1ce4b52ed7a65226c70c16c1c3c33ea25c57c560d748e03646ae`; it is test-only, not an acquisition input. Expected words, sample boxes and fixture paths occur only in tests.

Actual command:

```sh
docker run --rm --pull never --network none --read-only --cpus 1 --memory 512m \
  --pids-limit 80 --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges \
  --mount type=bind,src=/Users/bruno/projects/dentro,dst=/repo,readonly --workdir /repo \
  -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/repo --entrypoint python \
  sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550 \
  -B -m unittest rebuild.native.test_images rebuild.native.test_adapter rebuild.native.test_ocr -v
```

Actual result:

```text
Ran 30 tests in 11.486s

OK
```

Thirteen new actual CPU tests cover real object/asset/placement evidence, one genuine synthetic bitmap OCR crop, decorative-image nonexecution, vector-gap preservation, clipping/forms/overlap retention, pixel-rounding native protection, duplicate-request coalescing and independent-crop progress, alias failure propagation, ambiguous object membership, partial budget progress, deterministic repeated inspection, context/geometry/bounds/malformed-source rejection and missing-tool failure. Seventeen existing native/OCR regressions pass. An initial comparison rejected a real 0.0004-point pdfinfo rounding difference; the documented 0.001-point comparison fixed it without scaling coordinates. Independent review reproduced duplicate aliases consuming both jobs; the final suite observes only the two actual distinct Tesseract calls. Existing tools were reused; no package was added.

The subsequent canonical-input correction aligns this planner with D2's 10,000-character native word limit while retaining the same eight-MiB native candidate bound. A genuine 5,000-character native word outside the requested image crop now passes real Poppler/D2 validation and leaves independent image work eligible. The corrected combined image/uncovered/native/OCR suite passed 39 tests in 25.759 seconds; independent QA and the parent passed the same 39 in 25.743/25.656 seconds. The exact combined command and token-retention correction are recorded in [the uncovered-crop receipt](d34b-uncovered-ocr-verification.md).

Strongest alternative considered: treat missing native text or every embedded image as a recovery region. Rejected because the actual outlined fixture is not a text bitmap and the actual digital EMATER page's images are logos. This primitive provides physical image evidence and bounded requested recovery; vector-text recovery, relevance/decoration classification, persistent orchestration and the mixed-edition replay gate remain open.

## Independent producer acceptance

The frozen combined image/uncovered/native/OCR suite passed three actual CPU
runs: author `Ran 39 tests in 25.759s — OK`, independent QA
`Ran 39 tests in 25.743s — OK`, and parent
`Ran 39 tests in 25.656s — OK`. Raw [independent](d34-cpu-independent-tests.txt)
and [parent](d34-cpu-producer-tests.txt) logs are retained. These runs have no
network, SQL, GPU, model inference or new dependencies. The corrected long-token
checks use actual Poppler output and the real D2 decision, not fabricated native
acceptance. No complete mixed workflow or production acceptance is inferred.
