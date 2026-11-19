# D04 · Merged table row replay

The worker splits a possible merged OCR box on pixel-verified whitespace or a thin printed rule. It recognises each band using Tesseract's focused and raw-line modes. Both observations must agree on the literal text, match the original raster and account for every non-rule ink pixel. A crop with text crossing its boundary, or a replacement that would reorder neighbouring text, stays unresolved.

An isolated iaia PostgreSQL clone replayed the six HOB pages. The worker retained the previous region receipts intact, including the earlier Qwen observations, and made zero new model calls. It handled 51 regions and validated seven through focused OCR, matching the prior strict geometry result. It isolated two potential two-line regions on page 4 of PDF `4cc9a4e60f40…`, but text reached the left or right edge of both crops after the bounded expansion. All six pages still have unresolved regions.

The index retained its 1,202 existing units across 33 files, with those rows unchanged. PostgreSQL used the Portuguese search index and returned 1,145 matches for `concurso`. The six target pages remained outside search. An isolated regression using a lossless scanned fixture verified that a fully validated two-line region makes its page searchable. The interleaving regression verified that a page stays excluded when neighbouring text prevents a reliable row replacement.

The isolated suite reported `Ran 33 tests in 26.921s` and `OK`. BH Maps kept its original process throughout the replay. The backup container restarted during the interval. The replay did not control deployed services or publish to production.

Rebuilding a whole table cell is the remaining layout approach for clipped regions. It requires identifying the cell boundaries and revalidating every neighbouring word affected by replacement. Widening individual crops without that information can duplicate or reorder text.

Execution receipts remain on iaia in `dentro_d04_rows_qa` and `/home/iaia/dentro-root-audit.mEY79fIt/d04-rows-run/final-worker.log`.
