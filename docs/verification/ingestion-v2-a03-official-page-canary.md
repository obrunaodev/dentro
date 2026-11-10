# A03 — original TCE-MG PDF page checks

9 November 2026. Local, CPU-only checks on original public edition bytes from <https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf>; SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`; 992,491 bytes; 69 physical pages. The PDF is not committed. The test requires the original bytes supplied as `DENTRO_OFFICIAL_TCE_PDF` and checks the digest before extraction.

Physical page 22 contains an unrelated earlier audit concerning a municipality followed by the TCE/MG opening edital 1/2025 and an IT specialty, Ciência da Computação. Native extraction failed `table_or_column_layout`; Docling layout failed `numeric_evidence_missing`; OCR passed `automatic_quality_checks_passed`. A fixture-specific declarative boundary regex starts the edital at the original OCR heading and retains OCR page provenance. The opening act's retained excerpt excludes the preceding audit and contains the IT role. Its end remains unconfirmed because only one page was passed to the scanner. A pre-heading `CONCURSO` line is retained separately as an unresolved candidate; it is not evidence of another concurso. This test does not change application rules or automatically configure a source recipe.

Physical page 67 is the edital schedule annex. Native extraction passed validation and the existing official-event parser returned 10 November 2025 at 10:00 and 9 December 2025 at 18:00, America/Sao_Paulo, for registration, citing page 67. This only establishes page-level extraction, not that the workflow has associated the annex with the edital. These are historical as-published dates; the test does not assert current lifecycle status.

## Reproduce

Download the public official PDF separately, verify the checksum, and run with the existing local CPU image and model volume. No download or external API runs inside this test. Use an absolute local path to the PDF in the bind mount:

```sh
docker run --rm --cpus=2 --memory=4g \
  -v /private/tmp/dentro-a03-official-canary:/work:ro \
  -v /tmp/dentro-tce-20250909.pdf:/sample.pdf:ro \
  -v dentro-ingestion-v2-models:/models:ro -w /work \
  -e PYTHONPATH=backend:backend/tests -e DOCLING_ARTIFACTS_PATH=/models \
  -e CUDA_VISIBLE_DEVICES='' -e DENTRO_OFFICIAL_TCE_PDF=/sample.pdf \
  dentro-ingestion-v2-cpu:test python -m unittest test_ingestion_tce_official_page22 -v
```

Actual result:

```text
Ran 2 tests in 19.137s

OK
```

No Qwen or GPU was used. This is not a full 69-page queued worker/replay, production-source listing, organizer reconciliation, authenticated API, or browser test. Before claiming official end-to-end completion, replay must use all required validated pages and prove the relation from the original page 22 act to its separately published annex and to the canonical concurso; no existing/future unrelated acts can be assigned to it. The current replay design waits for every edition page to be validated, and the prior official canary found 60 of 69 pages rejected by native checks. Page 1 failed both Docling and OCR in the earlier bounded canary and may need the approved last-resort vision route; a full 69-page recovery has not been run. If any required stage or act boundary is unresolved, report the edition partial rather than fabricate success.

Strongest alternative: accept the whole page as edital evidence because it contains the title. Rejected: the same physical page contains an unrelated earlier municipal audit.

## Issuer acronym in dated opening heading

The original OCR text contains `EDITAL Nº1- TCE/MG, DE 8 DE SETEMBRO DE 2025`. Before the fix, `notice_identifier` returned `None` because its dated-heading pattern did not accept an issuer acronym between the number and date. The new generic pattern accepts a short, separated issuer acronym, including an optional slash-qualified suffix, but still requires a complete explicit date. It does not infer the year from the download, publication or URL. A focused synthetic case failed before the change and passed after it. The original official page canary now also checks `1/2025`; the canonical normalization is `1/2025`, equivalent to `01/2025`.

After the change, the prepared runtime returned:

```text
python -m unittest test_notice_identifier test_complete_notice_evidence -q
Ran 21 tests in 1.278s

OK
```

The CPU-only original PDF test returned:

```text
Ran 2 tests in 15.880s

OK
```

These assertions still do not show that the complete official act was admitted or that its annex was attached. Full replay and official source coverage remain separate gates.
