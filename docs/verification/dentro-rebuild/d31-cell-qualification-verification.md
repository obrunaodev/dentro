# D3.1 digital cell qualification · 2026-11-17

Implemented one bounded outcome in `rebuild/repair`: persist a shared offline
layout candidate and a separate native-backed cell/pair qualification for an
explicit current D2 page. Iaia migrations 0044–0046 preserve immutable candidates
and versioned proofs. This does not close all D3, approve facts or deploy anything.

The [initial cold-run output](d31-provisional-rule-one-tests.txt) records one
actual model call and `Ran 6 tests in 82.490s` / `OK`. It produced the retained
layout candidate `fdb57bf8776f86145bb29f7ec61ea046b6e58f9c206abd53d6435cd4fd811be7`
from actual EMATER page 2. This provisional rule-1 proof was subsequently superseded,
not overwritten. Its source PDF is the existing official-byte fixture with SHA-256
`c9780f72c31b4ee1d4cd2ecfca65fb0bc24326eacdd3801b69946cb5d70ae193`;
the test uses synthetic C transport with normal D1/D2 persistence and does not claim
a fresh blind discovery or changed official source.

Independent helper review found a false physical-row association when separated
role-word lines enclosed a salary line in their min/max envelope. Corrected rule 2
requires actual native word-band intersection and leaves ambiguous pairs pending.
It also retains partial cell proof and compact pending ranges on comparison limits,
instead of discarding the expensive converted candidate. Migration 0046 permits
rule 2 while retaining original rule-1 rows byte-identically.

The [corrected integration output](d31-cell-qualification-tests.txt) returned
`Ran 8 tests in 1.216s`, followed by `OK`, with `actual_layout_calls: 0`.
It reused the exact same layout candidate and native candidate
`46a014ba53ea790f3babd2a161d43540f1a982c229058139f312d7c29ca5ba40`.
Independent QA accepted this bounded slice after `Ran 8 tests in 0.401s` / `OK`
and `Ran 13 tests in 0.349s` / `OK` for the focused helper, with zero new model
calls and no blocking finding.
Tests show independent support for the role and salary cells with physical pair
evidence, while unmatched cells remain pending. Digit mutation, wrong geometry
and foreign document/page context withhold support. Cached replay adds no candidate
or decision, calls no model and leaves the native JSON unchanged. Partial comparison
budget proof retains supported cells and explicit gaps. Current-source revocation
prevents selection even when a layout/proof is cached. No runtime label, salary
value or sample bounding box is hardcoded into qualification logic.

The [README](../../../rebuild/repair/README.md) records the exact model-mounted
runner and normal one-page CLI action. It uses the already cached approved CPU
image, verified read-only model artifacts, the new isolated PG/S3 profile and a
2 GiB/one-CPU envelope; no package, model download, GPU or existing service change
was introduced. Current D2 source/policy is checked before selection and again at
commit; layout calls and canonical candidate hashing occur outside SQL authority
locks. Cold work uses the bounded shared execution lease. Layout identity excludes
source/policy; decision identity includes exact native/layout IDs and both policy
revisions. Conversion success never approves a table or page.

The strongest alternative was using model row order or whole-table conversion
success as proof. The physical-row counterexample and retained unmatched cells
reject that shortcut. This evidence establishes literal cell text/geometry and
supported pair relationships only. OCR, mixed pages, split headers, complete row
interpretation, operator UI and domain/catalog facts remain outside D3.1.
`git diff --check` returned no errors.

The parent independently reran the corrected integration after QA:
`Ran 8 tests in 0.739s` / `OK`, again reusing the retained model candidate.
