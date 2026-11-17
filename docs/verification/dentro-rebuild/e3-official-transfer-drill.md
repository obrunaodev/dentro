# E3 signed transfer of an official reference

The exact historical TRF6 Edital 1 and Cargo 2 record crossed from a proof-locked iaia PostgreSQL copy to a separate VPS PostgreSQL candidate through the real versioned HTTP route. The iaia copy retained the original DOU bytes, institution and publisher qualification, contest, act and offering identities, and their exact reviewed native word ranges. [Opening act](e3-opening-act-verification.md) · [Source-bound packet](e3-official-reference-verification.md) · [Producer](e3-official-producer-verification.md)

The isolated producer saved sequence 1 as one immutable envelope. The test client sent its original bytes over a candidate-only internal Docker connection to `/transfer/v2/catalog`. The message used the source acquisition instant `2026-11-16T23:08:53.989165Z` and distinguished physical PDF page 1 from printed DOU page 149. The envelope SHA-256 was `942554b29235e7e547daf49c3f3bca8a4428ba984e01ef96d905fc17d9cf3c05`.

The first signed delivery committed before the client dropped the acknowledgment body. The next two attempts sent the same envelope under fresh short-lived HMAC assertions and returned identical durable receipt bytes. The receiver rejected a v1 assertion on the v2 path and rejected the v2 message on the v1 path. PostgreSQL showed cursor 1, one receipt, one official revision, one official offering and zero synthetic rows. The historical row remained `verification_pending`, with unresolved IT and workplace evidence and selection disabled. The existing catalog endpoint reported an empty synthetic feed. [Receiver verification](e3-official-catalog-vps.md)

```text
PASS: app migrations applied=13 total=13
PASS: app migrations applied=2 total=15
PASS: app migrations applied=0 total=15
PASS wrong signed paths rejected, lost ACK replay returns same durable receipt ea8994e5-9f38-406f-8001-07cd2bfe95aa
```

The follow-up upgrade to app schema 18 kept the original official reference and acknowledgment. A test client signed a fresh sequence claiming that the same opening act belonged to a different contest with a new offering ID. The server rejected it. The original receipt still replayed, and the cursor, revision count and offering count all stayed at one. The migration backfilled one opening-to-contest binding. [Opening binding and migration tests](e3-official-catalog-vps.md)

This drill uses a temporary client to read the committed iaia envelope and send it through the actual VPS handler. It checks the exact two-database handoff and replay. The unified automatic producer acknowledgment and ordered delivery across both outboxes remain separate. Scope invalidation must preserve earlier immutable sequences and hold affected facts until withdrawal catches up. A public browser, active eligibility and production HTTPS were outside this drill.

The candidate initially inherited a non-internal bridge when Compose merged the IPAM override. It was recreated with `internal: true` and verified without published ports before data was sent. The app image used the existing amd64 base on the arm64 Mac explicitly. The API and database candidates were stopped after the result. The isolated PostgreSQL volume and logs remain at `/tmp/dentro-e3-joint.gMQzsT`.

Keeping a distinct reference schema lets the receiver preserve exact offering scope and life-cycle uncertainty. Reusing the synthetic packet's generic facts would leave that scope and the selection rule implicit.
