# D3.2 scan preflight · 2026-11-17

This is test-only visual/OCR assessment, not verified scan text or fact approval.
The image-only collector fixture has SHA-256
`05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`.
The existing CPU adapter produced 217 words at 200 dpi, Portuguese/English,
PSM 3, using Tesseract 5.5.0, Poppler 25.03.0 and Pillow 13.0.0. Its render hash is
`c67cfb966d62ec887fe5a5414db25c883b2352a9d8d20292c5b753cc6a6dd093`.

A visual checklist was frozen before inspecting the complete OCR output. Earlier
header exposure excludes the header from held-out scoring. The initial lower
resolution read also contained manual reading errors; those original entries
were retained, corrected explicitly after magnification and excluded from the
held-out score rather than attributed to OCR. Nine valid body checks remained:
six exact matches and three visible ordinal-marker errors. A separately
adjudicated 85-token body excerpt had four substitutions, without token insertion
or deletion. This is neither a blind full-page transcript nor a production
accuracy estimate.

The rendered page visibly uses raised feminine `a` glyphs for the selected
positions. OCR returns `18º`, `69º` and `294º` instead of the visual `18ª`, `69ª`
and `294ª`; their digit sequences themselves match. The wrong `18º` has engine
confidence 96.606270, while an exactly matched process identifier has confidence
90.504684. An accent was also lost in the selected excerpt. Confidence therefore
cannot establish literal correctness, and agreement between correlated engine
passes would not by itself provide independent proof.

The approved D3.2a implementation boundary is immutable source/render-bound OCR
observations, explicit pending word/crop references, source/lease checks, cache
reuse and bypass of accepted native evidence. It introduces no confidence-based
literal acceptance or silent correction. Independent corroboration, selective
last-resort vision and unresolved review remain required before calling scan text
verified; the parent D3.2 gate stays open.

The original checklist, corrected visual adjudication, rendered crops, actual
candidate and comparison remain test-only under
`/tmp/dentro-ocr-literal-preflight.ThM94L`. They are not extraction runtime inputs.
No application, database, package, model or GPU change was made by the preflight.
