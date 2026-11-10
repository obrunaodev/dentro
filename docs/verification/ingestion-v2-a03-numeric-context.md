# A03 — independently corroborate a tightly cropped numeric token

9 November 2026. Isolated `codex/vision-numeric-context`; local code only, not deployed.

The original 9 September 2025 official TCE-MG gazette PDF (SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`) page 9 was rejected by native, layout and OCR quality checks. Qwen's full-page and two-region transcriptions failed independent verification. A four-region transcription had 98.05% word agreement and 94.08 full-page OCR confidence but contained `7`, a number absent from full-page OCR. Two native parsers did find it. The existing isolated crop's OCR confidence was 28.42, so the transcription correctly remained unaccepted under verification revision 2.

The physical PDF shows the number is part of `art. 7º`. A two-point larger rendering keeps the numeric target inside the original detected word box while avoiding clipped punctuation; independent Tesseract OCR identifies the exact digit with 81.87 confidence. This is additional evidence, not permission to accept the model output without corroboration.

The change retains the existing isolated crop and all confidence, word agreement, native-parser and full-page numeric checks. Only if the isolated crop fails, it runs one bounded contextual OCR candidate with at most two points of additional padding. A candidate must have at least 75% of its recognized word box inside the original native-word box, confidence >=75, and exactly the required numeric token. Nearby numbers outside the original focus cannot substantiate it. The existing limit of four numeric regions per page remains. Verification revision advances to 3, permitting the existing explicit document re-verification policy to distinguish prior rejected results. This does not automatically reschedule rejected gazette vision jobs or run a GPU model; that remains separate work.

## Verification

The recorded four-region model response was not committed. Re-verification used the original PDF and saved response in a private directory, CPU-only existing image, fresh `DENTRO_DATA_DIR`, and independently reran page OCR and contextual-region OCR:

```text
docker run --rm --cpus=2 --memory=3g ... dentro-ingestion-v2-cpu:test timeout 120 python -m unittest test_vision_context_canary -q
Ran 1 test in 8.367s

OK
```

It recorded `independent_verification=true`, revision 3, contextual OCR confidence 81.87 and unchanged full `page_quality` acceptance. This is a recorded-response CPU recheck, not a new Qwen inference, an act replay, or catalog coverage evidence.

Synthetic contextual and adversarial tests, including outside-focus numbers, additional numeric tokens and <75-confidence candidates:

```text
python -m unittest test_vision_evidence -q
Ran 9 tests in 4.984s

OK
```

Prepared image + isolated PostgreSQL with `PYTHONPATH=backend:backend/tests`, test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`:

```text
python -m unittest test_vision_evidence test_pdf_ocr test_vision_regions test_document_pipeline -q
Ran 90 tests in 203.528s

OK
```

An earlier broader command mistakenly named nonexistent `test_document_quality` and returned `Ran 76 tests` / `FAILED (errors=1, skipped=30)`. The corrected suite above uses the existing test modules and configured PostgreSQL. A later method-label-only adjustment and two additional adversarial assertions were rechecked separately in the nine-test suite. The disposable PostgreSQL test container was stopped.

Strongest alternative: ignore the extra digit because the page has high word agreement. Rejected because an unsupported salary, deadline or legal reference could be a hallucination; the additional region must independently corroborate the exact numeric target.
