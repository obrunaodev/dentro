# C12: ALMG, TRF6 and EMATER processing checks

**Latest ALMG result:** [owned-act replay passed](ingestion-v2-c12-almg-final.md); earlier ALMG blocker descriptions below are historical.

The comparison is **incomplete**. These are isolated processing checks at the
frozen 6 November 2026 clock, not a live discovery or production coverage audit.
Source registry, selected-account setup and listing transport are simulated.
The downloaded PDFs are original official files; their SHA-256 checksums are
verified before processing. In particular, the TRF6 replay supplies a synthetic
association between the selected opening and the official homologation PDF; the
retained official inventory supports their relationship but the replay does not
independently verify live source-to-edital linkage.

- **EMATER:** original edital PDF, matching the previously retained checksum,
  reached `registration_closed`. Its page 8 gives 30 October 2026 at 17:00.
  Isolated replay: `Ran 1 test in 5.409s`, `OK`.
- **TRF6:** the PDF is scanned. The bounded CPU layout worker extracted its
  text; the final decision is `finalized`. Its passive phrase “fica devidamente
  homologado” previously produced no finalization event. Isolated replay after
  the fix: `Ran 1 test in 11.121s`, `OK`. The amended replay harness now drains
  layout and OCR worker queues instead of stopping after native extraction.
- **ALMG:** downloaded full gazette matches the previously retained checksum.
  On page 6, an isolated parser run establishes the act boundary and institution
  using a source-configured issuer pattern. It detects the past-tense finalization,
  but its scope remains `unresolved` without role facts from the opening edital.
  The full owned-gazette-to-catalog replay remains **unverified**. Do not count the
  act as global finalization: it homologates particular specialties only.

The general fixes add configurable issuer capture within an act and reject
conflicting issuer captures. They also recognize passive final homologation and
past-tense final results while keeping role restrictions. These are not rules
for particular institutions. The issuer pattern shown in the manual probe was a
source recipe used only to test the official page; it was not added to a live
registry or deployed.

Before ALMG can pass, establish the opening edital's role facts and the official
link to this bounded act, then replay the isolated act through the owned resource,
facts, projection and authenticated API. A generic whole-edition assumption was
rejected because the act names only selected specialties.

Verification used CPU-only disposable containers without production database
access. Regression suite on the bare metal after the first fix:
`Ran 71 tests in 16.262s`, `OK`; later focused event and issuer tests are reported
in the commit validation. No deployment was performed.
