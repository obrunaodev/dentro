# D3.4b derived uncovered-crop OCR

Implemented and tested locally on 2026-11-17. This is a candidate-only CPU I/O boundary, without SQL, persistence, leases, repair/header integration, browser interface, model inference or deployment. It does not close full mixed-page recovery or literal/fact approval.

`rebuild.native.uncovered.ocr_uncovered(raw_pdf, page, native, supported_word_refs, crop)` accepts one explicit unresolved original-page crop and the caller's current supported native word references. It binds the exact original document/page and complete native-candidate hash. The caller must derive supported references from trusted current native evidence; this helper accepts no incoming approval flags and makes no native acceptance decision.

The adapter renders the original page once at 200 dpi, retains the original requested-crop PNG hash, and makes a separate derived PNG. It fills only whole pixels lying inside selected native word boxes, using inward `ceil`/`floor` rounding and exclusive right/bottom bounds. Returned derivation metadata records each native word reference, unchanged original source box and global source-pixel mask rectangle. Nonzero crop offsets remain in original page coordinates. The input native object and original document bytes remain unchanged.

The actual derived PNG hash identifies the bytes fed to existing Tesseract TSV I/O. Both original/derived hashes, requested/actual crop geometry, mask configuration, actual tool versions, selected por+eng traineddata hashes/manifest, raw TSV hash, word text/confidence/boxes and native-overlap references are retained. Native word rectangles cannot establish exclusive ownership of their pixels: possible non-native content under every mask remains an explicit uncertainty. Interior rounding can leave edge fragments; the adapter does not claim complete native erasure. Any returned OCR word overlapping original native geometry is separately marked pending. All other OCR words are still unverified candidates, not accepted literals or facts.

One shared 90-second deadline covers profile inspection, render and engine work, with each render/engine subprocess capped at 45 seconds or remaining budget. Bounds are one crop of at most four million pixels, 256 unique sorted native mask references, two MiB each for original/derived crop PNG, TSV and candidate JSON, 4,096 original parsed OCR words, 512 UTF-8 bytes per retained word, at most 1,024 nearby native boxes and two million overlap comparisons. Native input follows canonical D2's 10,000-character word bound and eight-MiB candidate envelope, including native words outside the requested crop. Existing eight-MiB PDF/2,000-page/source-geometry bounds still apply. Unsupported input, global budget excess or process failure produces no candidate; retained native/source evidence is not replaced.

Token policy 2 preserves good words around an oversized OCR token. `words` retains its existing text/confidence/box shape with contiguous retained orders; `word_source_orders` maps those orders to original parsed TSV-word positions. `pending_token_refs` records exactly `source_order`, `bbox`, `confidence`, complete UTF-8 `text_bytes`/`text_sha256`, and reason `ocr_token_byte_budget`. It stores no truncated text or prefix. Good/held/good therefore retains both good words with mapping `[0,2]`; an all-held result remains `unresolved` with bounded pending evidence. The full bounded TSV hash is preserved. `configuration.token_policy_version` is 2; global byte/word/pixel/time limits are unchanged.

The clearly synthetic mixed-vector fixture copies the existing outlined official-act sample and adds the neutral fixture's six native words in its visually blank lower band. It is not an acquired official revision. Actual native extraction sees those six words; actual OCR on the derived crop returns the remaining outlined body. A retained visual-proof copy at `/tmp/dentro-d34-uncovered-proof-20261117/synthetic-mixed-vector.pdf` is 1,484,872 bytes, SHA-256 `9a3cd8d0183ed5e42baee3b663053ff7fe7759c2657dbf0ed50886ed0149315a`. The proof receipt reports six masks, 217 OCR words and zero OCR/native word overlaps for that particular fixture. All six possible overlap-under-mask gaps remain recorded.

That retained run's original requested-crop PNG SHA-256 is `b6187f2248b3c80e320095c02d072e1b1eed77588d10c754702d324e642165b4`; the actual derived engine-input SHA-256 is `0e7a430d08347470c55f41bd840405e39501d2316768f2f553d32a153bb0d914`. Tesseract is 5.5.0 and the actual traineddata manifest is `223c2c1e68103d01d02d46fe1235b5210728cb8b9b09efa23ac177cf1b26c0a3`. The source, original/derived PNGs, native/derived candidates and receipt are retained under that same `/tmp` directory. Sample text/geometry appears only in tests.

The retained OCR still emits the previously measured incorrect ordinal markers `18º`, `69º` and `294º`, including high engine confidence. This adapter does not correct or approve them; later independent literal verification remains necessary.

Actual command:

```sh
docker run --rm --pull never --network none --read-only --cpus 1 --memory 512m \
  --pids-limit 80 --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges \
  --mount type=bind,src=/Users/bruno/projects/dentro,dst=/repo,readonly --workdir /repo \
  -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/repo --entrypoint python \
  sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550 \
  -B -m unittest rebuild.native.test_uncovered rebuild.native.test_images \
  rebuild.native.test_adapter rebuild.native.test_ocr -v
```

Actual result:

```text
Ran 39 tests in 25.759s

OK
```

Eight uncovered tests use actual Poppler/Pillow/Tesseract to verify one physical render, actual derived engine input/hash, unchanged native evidence, original/derived pixel replay with zero changes outside the recorded masks, inward pixel containment, nonzero crop mapping, actual language-weight identity and pending native overlap. A controlled I/O response verifies good/514-byte Unicode token/good retention and all-held unresolved output without accepted truncation. A genuine tiny-font 5,000-character native PDF passes real Poppler and canonical D2 validation outside the crop, then allows independent recovery; the image planner has the same regression. Foreign document/page/geometry, invalid references/crops, truncated PDF, missing tools, an actual oversized output stream and an actual failing engine process reject. The other 31 image/native/OCR tests remain passing. No package was installed.

Independent QA reran the same 39 tests in 25.743 seconds (`OK`), and the parent reran them in 25.656 seconds (`OK`). The earlier 512-byte-token whole-crop rejection was returned for correction before acceptance; token policy 2 preserves partial work and bounded pending evidence instead.

Strongest alternative considered: remove PDF text operators before rendering. Rejected because text operators cannot reliably isolate only the already supported words and may participate in shared clipping/graphics state. Explicit derived masks are small, reproducible and preserve the uncertainty they introduce. Durable scheduling/cache integration, vector relevance, independent literal verification, mask-overlap recovery and whole-page coverage remain separate D3 work.

## Independent producer acceptance

The frozen combined image/uncovered/native/OCR suite passed three actual CPU
runs: author `Ran 39 tests in 25.759s — OK`, independent QA
`Ran 39 tests in 25.743s — OK`, and parent
`Ran 39 tests in 25.656s — OK`. Raw [independent](d34-cpu-independent-tests.txt)
and [parent](d34-cpu-producer-tests.txt) logs are retained. These runs have no
network, SQL, GPU, model inference or new dependencies. The corrected long-token
checks use actual Poppler output and the real D2 decision, not fabricated native
acceptance. No complete mixed workflow or production acceptance is inferred.
