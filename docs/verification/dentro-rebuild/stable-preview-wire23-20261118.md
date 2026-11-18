# Stable preview catalog upgrade · November 18, 2026

[The stable preview](http://127.0.0.1:18129/?historico=1) now serves release `5bd6c13` through the existing SSH LaunchAgent. The new loopback destination on iaia is port 18135. The browser continued to use the same application PostgreSQL database, and an authenticated session returned identical account data before and after the switch. The catalog sender retained the same source database. Application schema 23 and source schema 106 stayed in place.

## Rollout and replay

1. Saved private logical dumps of both preview databases on iaia. The initial source and app lane each held the same single EMATER acknowledgment. The source had no allocated tail, and the receiver had no blocked sequence.
2. Started the replacement browser API and signed receiver on separate networks. Confirmed health, the built browser asset, and exact session continuity. The browser API uses a separate credential and has the transfer endpoint disabled.
3. Fenced the three previous catalog worker processes, switched the sender, and replayed the exact old 2.2 envelope. The replacement receiver returned its stored signed acknowledgment. The competing option was an in-place upgrade. A sibling receiver and browser allowed the actual application account state and existing signed history to be verified before cutover.
4. Paused the replacement sender while applying the reviewed proof. A generic operator manifest supplies the official checkpoint, exact publisher qualification, and physical opening and role boundaries. The PDF passed the existing DOU, content-addressed storage, native policy 5, and typed authority checks. A clone first verified that the retained physical decision binds to the current policy and that a clipped heading fails without a new scope or sequence. The existing canonical publisher allocated the stable reference. The application projection was created by normal signed delivery.
5. Resumed the replacement sender and started the compatible reconciliation and reference workers. The reference worker skipped the already-published review. The old workers remain fenced, and the active worker processes restart under the preview Compose project. Keep compatible consumers on the lane after the first 2.3 acknowledgment. Recovery must preserve both committed histories and their cursors.

| Verification | Observed result |
| --- | --- |
| Original signed receipt | Sequence 1 remained byte-identical in both ledgers. EMATER remained visible in the reviewed catalog. |
| Fresh publication | One 2.3 historical reference, sequence 2, message `55c851f6-7c23-4be2-b255-0a0f022cad80`. |
| Enrollment replay | Same message, sequence and envelope SHA-256 `3f8b2eba4fb25ad55cf1a633d4fbf1b9f58d25e39a67d6e53dc99a8aa3746f8a`. |
| Signed HTTP replay | `PASS: staged receiver returned the same signed 2.3.0 receipt for sequence 2`. The source acknowledged and allocated through 2, and the app receiver cursor was 2 with no blocked sequence. |
| Browser | `PASS: the signed-in browser displayed exactly one reviewed CGU reference with the exact DOU link and selection disabled.` |

The [visible historical reference](http://127.0.0.1:18129/?referencia=01cc5fd7-8b6c-4d45-b716-f04d5bb18f5c) is CGU Edital 1/2026, Cargo 2, Tecnologia da Informação – Ciência de Dados. The exact printed role has no separate Área. Selection remains disabled until active admission has sufficient evidence. The enrollment runner reads evidence and locators from a reviewed manifest. The crawler, application and publisher use their existing generic paths. [Official DOU page](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=09%2F10%2F2026&jornal=530&pagina=155)

The preview's newly retained public-source PDF uses a private, preview-only bucket in an already-installed S3-compatible MinIO image on iaia. The bucket has no published port. Its document identity can read and write only the approved content-addressed prefix. Existing object pointers and storage services were preserved. Twenty-three original containers outside the three targeted catalog worker roles retained their exact runtime identity. The existing database backup container restarted under its prior configuration during the check and was outside the rollout. The isolated source clone was stopped with its evidence retained.

Private rollout receipts are under `/home/iaia/dentro-stable-wire23.kxPkDt` and the local browser evidence is under `/private/tmp/dentro-stable-wire23.4JLiV1`.
