# Assigning a contest from an official employer attachment

The ordinary E1 and E3 opening commands now accept a reviewed issuer binding from the Diário-to-issuer handoff. The bridge verifies the exact original attachment, the current gazette notice and canonical issuer, and the native opening immediately before the first identity write. It separates the contest UUID from the opening act UUID. The original direct gazette route still uses its own qualification and evidence.

## Verified replay

On disposable PostgreSQL 16, the normal C1 import and preserved MG gazette and issuer captures reproduced issuer binding `499b112df4c18a7be30d3010f95d440e2336e593adec49e32f336be83e9d9b89`. The application used DB migrations through current revision 88. The actual normal CLI assigned EMATER-MG contest `8d509c0b-ea2e-4ceb-a4e9-495519c10f3f` and opening act `3592a946-7260-4722-a7d8-09ba00badbe9` to that binding and the reviewed original page 1. The declaration specifies CLT. Its signed and published dates both read July 29, 2026. The separate dates stay distinct in the data model. [Original page and source evidence](e1-emater-opening-evidence.md)

A fresh isolated database restored from the pre-withdrawal PostgreSQL archive and ran the replay after independent engineering review. The output was `Ran 13 tests in 5.647s` and `OK`. It covered differently phrased official declarations, a quoted draft or annulled edital, negated CLT, wrong issuer or serial, stale source and missing boundary, stable non-autocommit replay, directory refresh, and native review withdrawal. The existing direct contest, opening and offering PostgreSQL integration tests separately reported `Ran 28 tests in 58.691s` and `OK`, including the real TRF6 opening and its distinct homologação.

## Authority and scope

The operator selects an existing immutable issuer binding. The commit transaction rechecks that binding, its current directory and gazette checkpoint, and the current reviewed PDF scope under the existing authority locks before assigning either identity. A withdrawn review invalidates future reads and assignments. A later directory revision requires a fresh independently verified binding. The PostgreSQL test changed an unrelated member through the normal directory reconciler and retained the same contest, act and original historical binding once the exact issuer was verified again. The tested allocation still reports `fact_approval=false`, and the test found zero catalog outbox rows for the contest. Later amendments require their own evidence and E2 disposition.

The strongest alternative was projecting the agency PDF through the direct gazette route. That route requires a distinct qualification and metadata that the agency attachment does not have. The explicit handoff bridge keeps the evidence truthful while reusing stable contest and act identity storage.
