# C12 — CEFET-MG edital 754/2026

**Latest outside-entry assessment:** [Receita and CGU evidence](ingestion-v2-c12-outside-assessment.md). The expanded comparison fails on the historical active CGU authorization.

## Finding

**Excluded from Dentro's IT concurso catalog.** The signed official edital
identifies a simplified selection to hire a substitute professor temporarily.
The vacancy is in the Department of Applied Social Sciences, covering finance
and accounting. It is not an IT-specific permanent statutory or CLT job.
The published registration period was 30 October–8 November 2026, but the
selection type alone excludes this case under the user's catalog rules.

The official institution's department article, dated 3 November 2026, identifies
754/2026 as a simplified substitute-professor selection. Its personnel-office
index links the 754/2026 entry to the official attachment page, which links the
signed four-page PDF. All four retained files are independently hash-checked in
the comparison manifest. The signed PDF has SHA-256
`6c1005c323e6ff5a48e9ccf494151f93b65d65ed79cd6fe8dbf5b313ed16a74f`.
The original DOU metadata remains in the evidence chain; the DOU body itself
was not fetched in this run.

Official sources:

- https://www.dcsa.cefetmg.br/2026/11/03/edital-754-2026-concurso-para-professor-substituto/
- https://www.segep.cefetmg.br/selecao-de-professor-substituto/
- https://www.segep.cefetmg.br/edital-754-2026_assinado/
- https://www.segep.cefetmg.br/wp-content/uploads/sites/177/2026/10/Edital-754-2026_Assinado.pdf

## Processing replay

A disposable CPU-only SQLite replay extracted page 1 from the hash-verified
official PDF, placed its actual text in a **synthetic listing record** and ran
selected-account source routing, admission and the authenticated catalog. It
recorded `temporary_selection`, created no workspace and returned an empty
catalog. Output: `Ran 1 test in 3.050s`, `OK`.

This proves the admission behavior once the official PDF text is available. It
does not prove that the deployed crawler can discover the PDF, obtain it, or
feed its extracted text into admission from the original DOU-only record. No
production data or services were modified.

The general admission change recognizes a numbered selection whose body has an
explicit simplified substitute-teacher heading, including line breaks. It
keeps a real concurso with historical references, and negated or future
headings, out of that exclusion rule. A broad exclusion of every occurrence of
“professor substituto” was rejected because it could discard a genuine concurso
that merely mentions an unrelated temporary selection.

## Source access

Standard TLS verification initially failed for the CEFET host because the
runtime could not build its certificate chain. For this read only, the missing
RNP intermediate and a GlobalSign cross certificate were obtained from a public
university's certificate repository. The intermediate's SHA-256 fingerprint
was independently matched against a certificate-transparency record and its
chain was verified against the system trust store; hostname and TLS verification
remained enabled. No host trust store or deployed crawler configuration was
changed. The crawler's source access therefore remains a separate integration
issue; it must use a correctly maintained trusted chain, never disable TLS checks.

## C12 comparison

All nine frozen sample cases now have a verified processing observation; no
sample case remains unresolved. The comparison still returns **incomplete**
because two previously captured active catalog IDs lie outside this nine-case
sample. They are not labelled false positives: they have not been independently
assessed by this benchmark. This result is not nationwide coverage or deployment
acceptance, and does not assert that every source, page or live workflow passed.

Verification:

```text
Admission regression suite: Ran 27 tests in 97.923s — OK
Official-PDF exclusion replay: Ran 1 test in 3.050s — OK
Coverage comparison tests: Ran 13 tests in 0.046s — OK
Replay evidence tests: Ran 3 tests in 0.013s — OK
```
