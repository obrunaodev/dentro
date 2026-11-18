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

## Review withdrawal and delayed replay

A fresh iaia PostgreSQL copy enqueued sequence 1 from the same reviewed official record. The normal Cargo 2 review withdrawal committed its cause, and reconciliation enqueued sequence 2. Its 2.1.0 authority hold retained the original DOU source, acquisition time, offering scope and citation. It withdraws reliance on that reviewed evidence. The publisher's original PDF remains part of the historical receipt. [Authority withdrawal verification](e3-authority-withdrawal-verification.md)

An independent VPS schema 18 candidate received both original stored envelopes through the real signed API. A correctly signed request with a different prior reference digest was rejected. Dropping the valid withdrawal's first acknowledgment and replaying it produced the same durable receipt. The original 2.0.0 acknowledgment remained verifiable. Sending the older reference as a delayed new transport event returned `stale`. The final cursor was 3, with three receipts, two official revisions and one suppressed offering. That row retained reference revision 1 and withdrawal revision 2. [VPS compatibility tests](e3-official-catalog-vps.md)

```text
PASS real seq1/v2.0 reference and seq2/v2.1 authority withdrawal
PASS valid signature with wrong prior source binding rejected before apply
PASS exact original and withdrawal ACK bytes replayed after loss
PASS delayed original revision was stale and same source acquisition time retained
PASS one suppressed scope, two revisions and three receipts after stale redelivery
```

The test used the original SHA-256 hashes `095b00263fb99bdbab4d2a9c0f8cadc848c2217676bb8dcbea302f13749931e2` and `e8d566f2d5c1e6e0384ce14cb350d7c2f810a0bf248873dbd2139af8a965c534`. The candidate network was internal with no published port. The test client and server exited. The retained VPS test volume and transcripts are under `/tmp/dentro-e3-withdrawal-joint.9o4pyD`. The verified path covers explicit review withdrawal and route-generation causes on iaia. Other changes to qualification and current authority remain release gates.

## Shared sender and retained acknowledgments

The sender ran on another iaia PostgreSQL copy of the real pair with a later synthetic event. Schema 78 held delivery until the acknowledgment migrations advanced it to 81. The default sender held at both official sequences. The isolated mixed sender attempted each exact head through FastAPI. Loss after the VPS committed sequence 1 left the iaia acknowledgment floor at zero. Replay saved the same receiver receipt, then delivery advanced through sequences 2 and 3 in order. An independent connection obtained the iaia lane lock before every HTTP attempt. The three stored acknowledgment hashes matched on both databases. [Delivery outbox verification](e3-delivery-outbox-verification.md)

A separate legacy candidate delivered 33 v1 events on schema 4. After upgrading to 81, the sender adopted 32 then one saved acknowledgment without replaying those events, and delivered only sequence 34. Final regressions printed `Ran 27 tests in 6.351s` and `OK`. The mixed sender is an explicit callable for isolated verification. Default production scheduling and the active catalog still require the remaining authority and lifecycle gates. The final test transcripts are under `/tmp/dentro-e3sendrecheck20261117` and `/tmp/dentro-e3sendrecheckv120261117`. Those test databases are stopped with their volumes retained.

## Reusable sender transport

`attempt_catalog_delivery` takes an already authorized catalog envelope and returns its verified receipt. It selects the v1 path for `1.0.0` and the v2 path for `2.0.0` and `2.1.0`. It signs the canonical request, verifies that version's receipt, and accepts only the existing `http://api:8000` and `https://api:8000` endpoints. It uses a five-second socket timeout, disables proxies and redirects, bounds the response body, and rejects a declared incomplete body. The legacy job selects v1 and commits its outbox read before calling the transport. It saves the receipt in a later transaction. Unified ordered selection and authority-hold reconciliation remain separate from this operation. [Sender](../../../rebuild/catalog/publisher.py) · [2.1 receiver](e3-official-catalog-vps.md#authority-hold-withdrawal)

The initial v1 and 2.0 transport trial ran the HTTP tests in the catalog image with Docker `--network none` and a loopback alias for `api:8000`. The suite printed `Ran 25 tests in 5.955s` and `OK`. It checked exact paths and request bytes, signed wrong-version and wrong-identity receipts, the socket timeout, loss and replay, truncated response framing, the 65,536-byte limit, redirect refusal and the synthetic job's v1 gate. The PostgreSQL check used a separate internal Docker bridge with no published host ports and tested the real VPS API. The verification scripts and logs remain under `/tmp/dentro-e3vps20261117`. [HTTP tests](../../../rebuild/catalog/test_catalog_delivery.py) · [Legacy replay tests](../../../rebuild/catalog/test_replay.py)

```text
PASS: v1 sender attempt matched the committed PostgreSQL receipt
PASS: v2 response loss left one durable history row and replay returned its exact saved receipt
PASS: actual PostgreSQL receiver savepoint rollback, saved ACK replay, conflict/gap rejection and stale withdrawal floor
PASS: unique test fixtures rolled back; persistent candidate fixtures unchanged
```

Automatically delivering either version from the legacy job was the strongest alternative. That job sees only the synthetic queue, so it cannot order the official stream or account for authority holds. The explicit transport attempt leaves those decisions with the caller.
