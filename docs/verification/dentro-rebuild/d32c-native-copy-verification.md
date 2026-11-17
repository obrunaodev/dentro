# D3.2c official native counterpart · 2026-11-17

**Accepted in isolation for the retained scan and qualified official-counterpart
path. D3.2's bounded scan-recovery gate passes.** D3.3 split-header work, D3.4
mixed-edition replay and the complete D3/D4 gates remain separate. This is Python
backend/CLI functionality, without a browser interface or deployment.

## Actual source and recovered text

The original scanned fixture remains unchanged:
`05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`.
Its 217 OCR words include wrong ordinal markers and an accent discrepancy.
The independently fetched [certified DOU page](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=01%2F06%2F2026&jornal=530&pagina=162)
has 194,999 bytes and SHA-256
`70df66c86f9e6172f0472c5f09e40a318f06d26e26d548e1d688b9c0f56efb2e`.
It contains the same TRF4 Edital 13, dated 29 May 2026 and published on 1 June,
edition 101, section 3, printed page 162. The returned PDF has one physical page.
Source/act dates, printed/PDF page numbers and each document's coordinates remain
distinct.

The normal bounded PublicHTTPS transport fetched it at
`2026-11-17T15:12:59.212751+00:00`; two earlier independent verified-TLS requests
returned the same bytes. The actual receipt was replayed inside the private
candidate network through the normal C, D1 and D2 APIs. It was not replaced by
invented notice text or HTML. The original scan's C transport is explicitly a
retained fixture; it is not a claim of a newly discovered official scan URL.

The [source workflow](evidence/d32-native-copy/direct-source-workflow.json) created
one C version and one new official origin, reusing the existing shared body and
native candidate. Its unchanged repeat consumed zero retained receipts, created
zero jobs and performed zero extraction. Live acquisition and retained replay
are labelled separately in the receipt.

The [actual counterpart replay](evidence/d32-native-copy/native-copy-actual-workflow.json)
retains 190 preferred official native words and 184 scoped OCR/native links.
It checkpoints 23 regions: 18 fully supported and five disputed. Original OCR
still says `18º`, `69º`, `294º`; preferred native evidence supplies `18ª`, `69ª`,
`294ª` with its own word positions and official URL. Disagreements are not silently
corrected or promoted to full-word support. Neither page approval nor salary,
role, lifecycle or catalog fact approval is granted.

The multi-column source includes unrelated text between native indices
1170–1278 and an adjacent heading partially overlapping the signature envelope.
Explicit fully-contained membership, current C2 act/issuer identity, unique
ordered anchors and start/stop controls exclude those words and the prior TRF3
prefix. Continuous index ranges, box intersections and whole-page string matches
are insufficient. The [reviewed scope](evidence/d32-native-copy/reviewed-scope.json)
is internal reviewed input; **automatic act association is false**. E1 still owns
automatic act assembly. These sample annotations are not runtime constants.

## Source admission and implementation

The [direct-PDF bridge](c-qualified-direct-pdf-bridge.md) closes a real missing
boundary: existing C2-qualified publisher pages could not enter D1's former
notice-handoff-only resolver. The new kind preserves actual acquisition provenance
and uses canonical current C1/C2 selection plus the active C3 route. No parallel
storage or job queue was added.

TRF4 was absent from the institution seed table, although already present in the
CNJ roster. A fresh verified-TLS capture of all nine original seed sources plus
its CNJ page passed normalization and independent review. Normal full-cohort
`synchronize()` admitted one new record among 12; the repeat changed zero records.
All eleven old records were preserved, with no C1 code or original seed-file edit.
The [registry](evidence/d32-native-copy/institution-registry.json) and
[compressed capture](evidence/d32-native-copy/institution-capture.json.gz) retain
that admission. No jurisdiction or job workplace was inferred for the new seed.
Normal C2 qualification was then repeated with stable IDs before direct admission.

Migrations 0058–0059 add reviewed pairing payloads, one-way withdrawal control and
immutable native-copy span decisions. Counterparts must have current qualified
direct C2 acquisition; an ordinary handoff download cannot mint this proof kind.
Both source/native contexts and current policy are rechecked at commit and read.
Pairing withdrawal cannot be undone by replay or a new policy revision. Pixel and
native proofs share one 64-proof read budget; overflow stays unknown. One long
valid OCR word is held independently, preserving other checkpoints and advancing
the bounded cursor rather than failing the batch.

## Verification and limits

Independent runs passed native-copy 10 tests (`22.742s`), shared mechanics 28
(`6.712s`), direct bridge 49 (`10.003s`) and the final long-word regression one
(`19.152s`). An earlier [focused parent regression](d32c-long-word-tests.txt)
also passed (`Ran 1 test in 29.844s`, `OK`). The parent reran all final tests together; [raw output](d32c-parent-tests.txt)
ends:

```text
Ran 88 tests in 23.835s

OK
```

Coverage includes direct-only admission, exact publication/act identity, valid
neighboring-act and prefix/tail negatives, either-source withdrawal, pairing
withdrawal, SQL rollback, replay, combined proof budgets, shared C2 writer fences
and preservation of existing listing/handoff/source-metadata behavior. The genuine
official-source replay was independently checked through normal `preferred()`
reads. Synthetic model responses never qualify the original scan.

After policy-changing tests, the same actual qualification was rechecked under
native policy 12 and verifier policy 18. It created zero new qualifications;
23 small new-policy decisions reuse the retained evidence. Repeating those
decisions creates zero rows. No model inference, GPU work, package installation
or service restart occurred. Qwen accuracy remains unqualified and belongs to D4;
this preferred deterministic recovery does not depend on it.

The strongest alternative was forcing pixel inference before recovery. It was
rejected because the certified native source supplies direct literal evidence.
Requiring a fabricated notice to fit the previous bridge was also rejected.
This proves one reviewed source/act path, not nationwide discovery, automatic
association, every scanned PDF or full catalog completeness.
