# D04 · Official annex comparison

The scoped audit accepts exact PDF digests, physical page numbers and bounded word rectangles. It reproduces the held OCR checkpoint and rejects cropped words and stale evidence. It compares the scanned and native text, numeric tokens and rendered crop hashes. The result is supporting evidence and carries no source authority or page approval. The audit writes no catalog or search state.

## Six-page isolated replay

The fresh iaia database `dentro_d04_annex_qa` replayed all six HOB pages through the existing extraction worker, preserving the original receipts and all 1,202 prior indexed rows. Page 4 of the first retificação passed and entered Portuguese full-text search. The five remaining pages stayed outside search. The index has 1,203 of 1,208 units across 33 files, with 1,146 matches for `concurso`.

| Held page | Official counterpart | Remaining source gap |
| --- | --- | --- |
| Retificação 01, p3 | Original PBH Annex VII, p1 | The original Doutorado cell and diploma wording corroborate the scan. Some target words cross the crop boundary. The logo remains unresolved. |
| Retificação 01, p5 | Amended IBGP Annex VII, p3 | The physician tables share the visible wording. OCR boxes cross the border and interleave with adjacent columns. The final total row is clipped. |
| Retificação 01, p6 | Amended IBGP Annex VII, p4 | The revised template contains nine printed form blocks. Nineteen field marks and one logo remain unresolved in the scan. |
| Retificação 02, p1 | Original PBH Annex I, p8 | The printed PcD heading and role rows corroborate the older wording. Several word boundaries and the logo remain unresolved. |
| Retificação 02, p2 | Amended IBGP Annex I, p14 | The revised role 632 cell confirms `01` in the PcD field. The scan OCR did not produce that numeral. Other region boundaries and two logos remain unresolved. |

A direct annex substitution could import amended wording into a region labeled `ONDE SE LÊ` or omit marks visible only in the retificação. The original and revised documents are distinct evidence, and none of the audited target crops matched its counterpart byte for byte. The full-cell and exact-glyph proof remains the publication gate.

The pinned isolated suite reported `Ran 36 tests in 47.526s` and `OK`. The final focused run reported `Ran 3 tests in 8.307s` and `OK`, exercising held and indexable cases. Source digests and origin links are in the [previous cell replay](dossier-d04-cell-replay.md). Execution receipts are on iaia in `/home/iaia/dentro-root-audit.mEY79fIt/d04-annex-run/`. No GPU calls or production deployment occurred. BH Maps kept the same process.
