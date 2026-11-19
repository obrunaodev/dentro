# D04 · Full-cell reconstruction replay

Commit `7306644` detects closed table cells using physical rules in the exact page raster. It replaces an entire contiguous word span only after every line is corroborated and neighboring text order remains valid. The candidate records the original words, rule positions, raster hashes and competing OCR observations. Changed numeric tokens, ambiguous neighboring order, and incomplete ink coverage hold the replacement. PostgreSQL fences the result against the current CPU evidence and previous review receipt. Previously unresolved pages can be replayed in an explicit scope without erasing prior evidence.

## Six-page isolated run

The worker replayed 51 unread regions from six HOB pages on a new isolated iaia database. It found ten physical cell frames. The two page 4 cells that previously clipped text each had seven detected lines. Five lines per cell passed, including both formerly clipped lines. The other four lines had conflicting OCR and kept both cells unresolved. Page 3 had one seven-line frame with five lines corroborated. Page 5 and the two pages of the second retificação also encountered mismatched source word geometry, ink reaching a boundary, or insufficient independent coverage. Individual lines do not make a whole cell searchable.

| Source digest prefix | Pages | Frames | Pages indexed |
| --- | --- | ---: | ---: |
| `4cc9a4e60f40` | 3–6 | 4 | 0 |
| `efe803cfeae4` | 1–2 | 6 | 0 |

A separate CPU experiment found high-confidence agreement on incorrect letters across several cropped readings. The bounded block reading provided useful contradictory evidence, so agreement alone could not certify the cell. The official revised Annex VII also shared long passages with the first retificação but could not be certified as its exact visual counterpart. Page 3 explicitly shows the prior wording. One numeric glyph remains ambiguous between the raster OCR and the revised native copy.

The replay retained the original 1,202 index rows verbatim, with 1,145 matches for `concurso` through the Portuguese text index. Total coverage stayed at 1,208 units in 33 files. The isolated regression suite returned `Ran 56 tests in 36.961s` and `OK`. It checked positive indexing from a fully certified lossless cell, plus rejection for invalid geometry, changed numeric content, wrong neighbor order and stale receipts.

No GPU calls or production deployment occurred. The exact replay is retained on iaia in `dentro_d04_cells_final_qa` and `/home/iaia/dentro-root-audit.mEY79fIt/d04-cells-run/final-worker.log`.

## Independent CPU corroboration

Commit `cf037f1` adds an explicit isolated replay with the recognizer already present in the extraction image. It runs offline on the CPU through OpenCV DNN. It corroborates a line only when the literal reading is stable across distinct image preparations and matches a word layout that accounts for the source ink. It retains structural and numeric guards. The final regression suite returned `Ran 62 tests in 43.090s` and `OK`.

The six-page replay corroborated all four disputed lines on page 4. The Mestrado cell fully validated, resolving two regions on that page. The Doutorado cell remained held because the original OCR used `0` where the new reading used `o`. Page 3 has one line where engines agree on the text but cannot independently separate all glyph pixels from the physical table rule. Page 5 has OCR boxes that span a visible border and an interleaved sequence of two columns. Those failures require different source evidence and cannot safely be fixed by widening the crop. The other held pages also include graphics and form marks beyond the cell-reconstruction path. All six pages remained outside search at this checkpoint.

Isolated evidence is in `dentro_d04_independent_qa` and `/home/iaia/dentro-root-audit.mEY79fIt/d04-cells-run/independent-worker.log`.

## Original image glyph evidence

Commit `28c8dcf` adds an explicit exact-glyph replay for a specific class of zero/lowercase-o confusion. It requires an original opaque PDF image with a verified placement, complete source glyph isolation, two byte-identical lowercase-o witness glyphs in distinct cells, and an independently recognized genuine zero whose shape differs. It also verifies that the old and replacement OCR locations identify the same glyph. Earlier evidence remains intact. A bare confidence adjustment would not establish those conditions.

The final isolated six-page run admitted only page 4 of the first HOB retificação (`4cc9a4e60f40…`). Both complete cells validated, resolving orders 99, 104, 126 and 131. The new row is searchable using the reconstructed phrase and the indexed corpus grew from 1,202 to 1,203 units. Portuguese GIN search for `concurso` increased from 1,145 to 1,146 matches. All 1,202 pre-existing indexed rows matched verbatim, and the other five HOB pages stayed out of search. Coverage is 1,208 units across 33 files.

The pinned suite returned `Ran 66 tests in 45.334s` and `OK`. The exact row is in `dentro_d04_glyph_final_qa`. The execution receipt is `/home/iaia/dentro-root-audit.mEY79fIt/d04-cells-run/glyph-final.log`. No new Qwen calls, service changes or production deployment occurred.

Independent review found that an unfinished PDF path can cross a balanced `q`/`Q` pair and alter an image's later clipping rectangle. Commit `3ac9ae3` rejects this case and inherited text clipping. A Poppler fixture verified the visible clipping hole. The original HOB page still qualified. The final pinned suite returned `Ran 68 tests in 43.926s` and `OK`, and the six-page rerun retained exactly the same sole admission and index counts. This follow-up receipt is `/home/iaia/dentro-root-audit.mEY79fIt/d04-cells-run/glyph-checked.log` alongside the isolated `dentro_d04_glyph_checked_qa` database.

## Official counterpart evidence for held pages

Two supplemental employer PDFs were retrieved from the official PBH site on iaia with HTTP 200. They are retained outside the 33-file extraction cohort.

| Official PDF | SHA-256 | Scope |
| --- | --- | --- |
| [Original Annex VII](https://prefeitura.pbh.gov.br/sites/default/files/estrutura-de-governo/hospital-municipal-odilon-behrens/anexo-vii-criterios-para-prova-de-titulos.pdf) | `db15de4342db853d4fe3ed327d57c37d936a467ef7eae6e310ea6689c47f6a2c` | Page 1 confirms all seven lines of the old Doutorado cell reproduced on page 3 of the first retificação. The last scan line touches the table rule. A byte-identical prefix in two other scan cells ends before a ninth row of glyph ink that the rule obscures. |
| [Original Annex I](https://prefeitura.pbh.gov.br/sites/default/files/estrutura-de-governo/hospital-municipal-odilon-behrens/anexo-i-requisitos.pdf) | `ecbe92304702f3bc409cc648502621ab5e51810c6a12eb51b40645c983bf1200` | Page 8 supports the old rows in the second retificação, page 1. Its amended counterparts are in page 14 of the [official IBGP amended Annex I](https://novo.ibgpconcursos.com.br/rest/concurso/download/edital/23143/?file=site/anexos/708/01%20-%20ANEXO%20I%20%E2%80%93%20REQUISITOS_Retifica%C3%A7%C3%A3o%202.pdf), in the original cohort. |

The amended Annex I confirms the `01` PcD field for role 632. Its qualification text differs from the original annex. Native copies corroborate the corresponding table version and provide review evidence. This run applied no cross-document substitution and recorded no additional index admission. The two supplemental PDFs remain in the same iaia evidence directory.
