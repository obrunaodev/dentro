# V10-C blocked by ownership expansion

Isolated branch codex/page-validation-v10-c starts at 1dd1d60. Previous drafts and production services untouched. Native, layout, OCR, then cached vision candidates were freshly validated by the restricted worker. No live Qwen/GPU calls occurred.

64/69 pages accepted. Unresolved: 8 and 20 numeric_occurrence_missing; 14,15,21 numeric_evidence_missing. Page65 passed the fresh worker in the last-resort cached vision round. These results do not establish all release gates for positional evidence.

First full strict replay failed after 320.828s because five pages exhausted available candidates. A second replay explicitly retained unresolved pages, as V10 permits. Output: Ran 2 tests in 334.814s, OK. HOWEVER that passing harness exposed an insufficient assertion: parent expanded to 22–67 rather than original 22–62; annex remains 67–69. Facts increased to49 instead of44. This is a release blocker, not success. The stored observed receipt says qualified_sample because inherited B5 harness was permissive; that label MUST NOT be interpreted as V10-C qualification.

Added strict original opening-end assertion after indexing. It is not yet rerun and is expected to fail against the observed result. Next task: inspect selected accepted page62–67 text/stage and section_end_pattern, determine why the proven next-section heading is not recognized, then implement a generic normalized heading/boundary fix with real-original regression. Do not fix by hardcoding page62 or excluding valid pages. Keep the expected page in the private manifest test oracle only. Verify no next-section text leaks and restore44 owned fact pages.

Also retain unresolved numerical failures until extraction/proof is repaired. Alternative: declare completion from the inherited passing test. Rejected because same-workspace and self-consistent fact counts do not prove correct ownership. V10-C is incomplete. No deployment.
