# D1–D4 combined local replay · 2026-11-17

The isolated extraction and review replay passed on a fresh PostgreSQL 16 and S3 candidate.

```text
Ran 191 tests in 570.252s

OK
```

Actual offline Docling converted the retained EMATER table and one further page for adjacent-header evidence. The row paired `Analista de Sistemas I` with `R$ 5.516,72`. A changed salary digit stayed pending, the repeated table qualification made zero additional model calls, and native evidence survived the mixed-region replay. The suite also recovered after actual process termination during native extraction, mixed OCR and vision dispatch. [D3.1 cell qualification](d31-cell-qualification-verification.md), [D3.4 mixed recovery](d34-mixed-workflow-verification.md)

Real Qwen capacity and accuracy, new independently accepted OCR literals, naturally split real-world headers, and the production release gate remain open.

## Reproduced failures and repairs

The first combined run reached `Ran 145 tests in 276.246s` and `FAILED (failures=1, errors=7)`. The D2 retained EMATER test expected a named source from an earlier candidate. It now uses the D1 retained official replay to register, acquire and promote the PDF in its own source scope. The TRF4 cases needed the reviewed C1 institution snapshot, which the final candidate imported through the normal synchronizer. [D3.2c native counterpart evidence](d32c-native-copy-verification.md)

The Docling worker also failed in a container whose numeric user had no passwd entry. The adapter starts native tools with a small explicit environment. Docling calls `Path.home()` during import and raised `RuntimeError: Could not determine home directory.` The worker now supplies its own temporary directory as `HOME` before import. The regression drives the actual offline conversion while forcing the passwd lookup to fail. It reported `Ran 1 test in 44.006s` and `FAILED (errors=1)` on the original code. Inheriting the caller's home would make the offline conversion depend on the caller's account and files.

## Connected review workflow

The D4 review test imports a synthetic mixed PDF through the normal source and document pipeline, checkpoints its native page and runs Tesseract on a real image placement. The observed bitmap contains `RECOVERY 2468`. A trusted loopback gateway first returns a capacity receipt with zero charged attempts. Once the test makes that receipt due, the gateway binds a one-use permit to the rendered crop and returns the deliberately wrong `RECOVERY 2469`. A fresh database connection processes a second source alias and reuses the first response. An operator rejects the candidate with a citation to the original dispatch. Opening the case again through the original source returns the same case. The wrong transcript remains available for audit and creates no approved character span or fact.

The separate dated-correction fixture exercises the exact same-issuer and process checks, resolution of one scoped case, and reopening after authority withdrawal. Its publication assets and correction are synthetic. Simply inserting a candidate at the database boundary would leave the link from the permit response to a real review case unexercised. [D4-C correction and review scope](d4c-vision-review-verification.md)

PostgreSQL confirmed one review case with the history `opened,reject`, one uncharged wait, one charged dispatch, one stored candidate, zero character decisions for that candidate and zero catalog results in the isolated database.

## Candidate and invocation

Dedicated PostgreSQL 16 and SeaweedFS containers used candidate-only Docker bridge networks without published ports. Docker reported `internal=false` after merging the explicit-subnet Compose overrides. The suite used retained source inputs and the loopback test gateway. Migrations `0001`–`0072` ran against the fresh database. The previously retained registry seed was restored before the D3.2c snapshot import. The CPU client mounted source baseline `f7ed205` and the changes verified here read-only, ran as UID 501 with one CPU and 2 GiB of memory, and used the existing pinned image `sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`. The checked model manifest used existing offline CPU weights. All 89 pre-existing container IDs and states matched the initial inventory after the candidates stopped. [CPU image and model provenance](d3-cpu-readiness.md)

```sh
DENTRO_LAYOUT_MODELS=/models DENTRO_LAYOUT_MANIFEST=/model-manifest.json \
python -m unittest \
  rebuild.evidence.test_runtime rebuild.extraction.test_runtime \
  rebuild.native.test_adapter rebuild.native.test_ocr rebuild.native.test_images \
  rebuild.native.test_uncovered rebuild.native.test_pixel_vision rebuild.native.test_layout \
  rebuild.repair.test_runtime rebuild.repair.test_header_runtime rebuild.repair.test_scan_runtime \
  rebuild.repair.test_verification_runtime rebuild.repair.test_native_copy rebuild.repair.test_mixed_runtime \
  rebuild.repair.test_vision_runtime rebuild.repair.test_vision_dispatch rebuild.repair.test_vision_review_runtime -v
```
