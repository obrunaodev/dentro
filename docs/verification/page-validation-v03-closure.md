# V00–V03 gap audit and V03 closure

Date: 2026-11-10. Base `14f970a`. Changes are isolated on `codex/page-validation-v03`; no other drafts, live services, database or GPU workloads were changed.

## Closed

- V03 now separates `collect_vision_evidence`, which reads the digest-pinned PDF and runs OCR and positional proof collection, from `assess_vision_evidence`, which evaluates that evidence without file access. `propose_vision_validation` composes them. The assessment remains a proposal; it is not a security boundary and must never be exposed as one.
- V02 storage now represents every finite Python binary64 float reversibly as a reserved JSON object `{"$dentro_float64":"<float.hex()>"}` before canonical hashing/storage. Retrieval decodes the representation, preserving the exact binary value including negative zero. The marker is rejected in input objects so ordinary user data cannot be confused with encoded decimals; NaN and infinity are rejected. This is an explicit content/result encoding amendment to V01's no-float canonical JSON rule: the hashed JSON still contains no JSON floating-point numbers. The hex string is canonical Python `float.hex()` notation and must be decoded equivalently by any future non-Python reader. Extractor and policy revisions must change if encoding semantics change. Existing records without floats preserve their canonical bytes.
- Added SQLite and PostgreSQL candidate/decision decimal tests, including result storage and candidate retrieval, and a synthetic OCR/proof proposal-to-storage test. The test does not imply that its artificial empty dependency manifest is trusted or production-ready.
- V02's formerly unverified PostgreSQL adapter checks were closed in `page-validation-v02-postgres.md`; this run repeats them with decimals.

## Verification

With the original PDF and matching retained response mounted read-only, the isolated CPU image reported:

```text
python -m unittest test_page_validation_proposal test_positional_url_evidence -q
Ran 24 tests in 5.978s

OK
```

An isolated PostgreSQL 16 container and the CPU image reported:

```text
python -m unittest discover -s backend/tests -p test_page_validation_store.py -v
Ran 14 tests in 0.524s

OK
```

The first combined CPU run also passed 30 non-PostgreSQL cases with 7 PostgreSQL cases skipped (`Ran 37 tests ... OK (skipped=7)`); those PostgreSQL cases were then run separately as above. The temporary PostgreSQL container and network were removed. `git diff --check` returned no output.

## Prior-phase audit and remaining boundaries

- V00: source mapping explicitly records unknown indirect and uncommitted-draft callers; a full migration must trace them. No claim was made about current production deployment or privileges.
- V01: separate validator credentials and protected database authority remain specified but not implemented or verified; this is a release gate for V04 and deployment. The decimal encoding amendment above resolves the original contract conflict.
- V02: schema and store/resolver cases pass on both databases. Dependency provenance, existence, page binding and revocation are not yet enforced; candidate and evidence rows are not protected from direct privileged SQL mutation. Imported data and an externally supplied assessment must not be treated as trusted decisions. These are V04 trust/integration gates, not complete features.
- V03: the original sample passes the isolated proposal path, but fresh PDF parsing and OCR must be run under the bounded supervisor, with pinned candidate and dependency identities. Current OCR caching and independent evidence provenance require review at integration; a cache's own Boolean or content-addressed name is not authentication. No worker, replay, act, fact, chat, browser, deployment or production catalog acceptance is demonstrated here.

Strongest alternative: persist JSON floats directly and rely on default JSON formatting. Rejected because serialization can vary between runtimes and silently alter decision identities; the tagged exact binary representation keeps the canonical JSON number-free.
