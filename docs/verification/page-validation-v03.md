# V03 — Evidence-aware vision proposal

Date: 2026-11-10. Base: `16f31f9`; isolated branch `codex/page-validation-v03`. Started 13:27 -03 and completed within 45 minutes. This is not deployed or connected to the crawler.

Added an uncommitted vision validation proposal that pins PDF bytes by digest, verifies the native page against the pinned PDF, recomputes independent OCR using the existing CPU path, and only then invokes the existing narrowly scoped URL-continuation proof. It checks missing numeric occurrences, rather than sets alone; an ordinary accepted page has the ordinary reason and no URL proof. Input OCR acceptance claims and supplied proofs do not establish independence. This function does not write a decision or authorize publication.

Verification: the existing isolated CPU image ran `python -m unittest test_page_validation_proposal test_positional_url_evidence -v` with the private official PDF and the digest-matching retained four-region candidate mounted read-only. The original PDF test recomputed OCR and the URL proof without GPU use. The synthetic cases exercise forged claims/proofs, numeric changes and omissions, repeated occurrences, wrong digest/native, normal acceptance, geometry and existing proof adversarial cases.

```text
Ran 22 tests in 6.039s

OK
```

The first official test run used a different saved candidate and failed two existing candidate-hash assertions; no validation was accepted from that run. The handoff identified the correct four-region candidate; the second run above passed. A separate manual run with the other retained response also returned `accepted` / `url_continuation_verified`, but it is not the handoff fixture.

Remaining: this proposal mixes evidence collection with assessment and is not yet wired to the durable supervised worker, decision storage or consuming paths. Candidate/decision serialization still rejects decimal OCR metrics; settle encoding before integration. The candidate/dependency identity and trusted-database-role boundaries are not enforced by this standalone function. Actual page selection, generation/lease checks, queues, replay, source ownership, catalog and browser publication remain unverified. Existing consumers continue their previous behavior. Original documents and text are not committed.

Strongest alternative: trust the retained proof or `independent_verification` Boolean. Rejected because an imported payload could fabricate both without fresh independent OCR or proof regeneration.
