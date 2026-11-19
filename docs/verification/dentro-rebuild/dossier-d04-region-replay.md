# D04 · HOB unread-region replay

A clone of iaia's isolated D04 database retained the first-pass sample receipts. The worker reopened only the six previously sampled HOB pages. It reproduced the exact CPU checkpoint, processed each detected unread region in order, and preserved the original page's text while validation was incomplete. Existing indexed units were byte-for-byte equal at the database row level before and after. No records outside the six-page scope were processed.

| PDF digest prefix | Page | Regions | Focused CPU validated during replay | Qwen calls completed | Index status |
| --- | ---: | ---: | ---: | ---: | --- |
| `4cc9a4e60f40` | 3 | 4 | 0 | 4 | Withheld |
| `4cc9a4e60f40` | 4 | 4 | 0 | 4 | Withheld |
| `4cc9a4e60f40` | 5 | 7 | 0 | 7 | Withheld |
| `4cc9a4e60f40` | 6 | 27 | 11 | 16 | Withheld |
| `efe803cfeae4` | 1 | 4 | 0 | 4 | Withheld |
| `efe803cfeae4` | 2 | 5 | 0 | 5 | Withheld |

All 40 Qwen calls completed. Of those regions, 30 lacked a usable focused CPU reading and 10 lacked agreement between Qwen and that reading. A later check of the 11 CPU-only receipts found seven that also satisfy the final requirement that the two word boxes cover at least 75% of each other. The tightened geometry rule ran in the regression suite. The GPU run used the earlier overlap rule and published none of the six pages. The index still contains 1,202 of 1,208 units across 33 files. PostgreSQL used the Portuguese search index and returned the same 1,145 matches for `concurso`.

The raster inspection showed multiple OCR boxes spanning text from two separate printed rows, including boxes crossing table rules. Other boxes contain logo lettering, underscores and form marks. A single-word reading of such a box cannot establish that every printed word was recovered. The repair handles detected word gaps and preserves unverified observations. Closing the remaining real pages requires separating the affected printed rows with independently verified geometry, or a source-bound review capable of attesting to the exact regions. Turning whole-page Qwen transcripts into search entries would bypass that verification.

The pinned CPU and PostgreSQL regressions returned `Ran 59 tests in 25.856s` and `OK`. A passing fixture verifies that a page becomes searchable only after all its regions have validated. BH Maps was temporarily stopped under the shared GPU reservation, restarted on its original container, and confirmed running after the isolated model and client were removed. No production deployment was performed.

Isolated evidence remains on iaia in `dentro_d04_regions_qa` and `/home/iaia/dentro-root-audit.mEY79fIt/d04-regions-run`.
