# D3.4 bounded mixed-page workflow · 2026-11-17

**Implemented and independently verified on the isolated local candidate.**
This accepts the mixed-region backend/CLI mechanics. It does not grant literal,
whole-page, table, row, fact or catalog approval. Real Qwen interpretation, broader
native-counterpart recovery, a naturally split real-world header and the complete
D4/release gates remain open. No existing service was changed or redeployed.

## What runs

The ordinary retained C → D1 → D2 writers establish current source and native
checkpoints. Explicit unresolved regions then use either actual image placement
or uncovered/masked CPU OCR. Native evidence stays unchanged. One immutable
region ledger stores requested input before heavy work, claim metadata, held
reasons, failures and pending observations. The existing shared execution lease
coordinates physical work; there is no second job queue or copied PDF/native
payload in the ledger.

`mixed_cli` offers bounded recovery, pending-request discovery and resume from an
intent ID. `mixed_read` returns bounded observations, held token references and
uncertainty. These functions are backend/CLI only; no browser controls exist yet.
No read invokes extraction. A current exact mixed decision is required before
later independent character verification can select its OCR candidate.

### Command-line follow-up

The initial D3.4 commit omitted the tracked `verification_cli --region` wiring.
A focused follow-up passes that exact decision through work, retry, evidence and
read actions. Independent review checked all four actual function signatures.
An actual subprocess regression verifies a valid mixed-region read, rejection
without the required region, rejection of a foreign region, empty failure output
and unchanged payload count: [raw result](d34-cli-region-tests.txt),
`Ran 1 test in 16.092s`, `OK`. It invokes no model and advances no policy.

The tests use clearly synthetic PDFs containing retained outlined official text
plus native text, and real bitmap/native combinations. Acquisition transport is
explicitly retained test input; no newly discovered official mixed edition is
claimed. Actual Poppler/Tesseract and normal PostgreSQL/S3 persistence run in
disposable CPU-only clients on the Mac, using the previously pinned image. This
is not an iaia deployment or a performance benchmark of that host.

## Corrections demonstrated before acceptance

- **Durable input:** killing a worker after its committed claim leaves the crop,
  method, page and native binding discoverable. A fresh connection resumes using
  only the stored intent ID, after the expired lease becomes reclaimable. An
  already completed independent crop is not processed again.
- **One physical OCR:** the independent reviewer measured two Tesseract calls for
  the same scan/image crop with one stored payload. Image recovery now uses the
  existing scan crop normalization and physical key; shared mirrors also coalesce.
  Masked processing retains its distinct exact native/mask derivation identity.
- **Partial retention:** an oversized token keeps its full length/hash and source
  order while good words survive. Verification planning splits at held-token gaps
  and native overlaps. Neither a high engine score nor omitted uncertainty can
  approve a literal. Required mask uncertainty is reconstructed at the boundary.
- **Finite failures:** the third failed attempt is exhausted. Pending discovery
  excludes nonrunnable exhausted requests; resume checks the current lease before
  expensive replanning. Historical exhaustion does not prevent a later trusted
  lease reset from being recognized. Stale-context requests are not silently
  upgraded to a new native/policy revision.
- **Atomic boundaries:** mutated native input, source/policy changes, SQL failure
  and late lease expiry cannot publish a new candidate/alias/observation result.
  Earlier successful evidence and rejected/failure records remain available.

Image planning failures are a finite **per-method hold** with a stored reason,
not rejection of the page. The same crop can still use explicit uncovered
recovery; that fallback is regression-tested. This slice has no operator reset or
replanning command. Those interfaces must not be represented as automatic recovery
or shifted to the user as an unexplained review task.

Migrations 0062–0064 add the region ledger, OCR observation rule 2 and requested
intents. Applied provisional history is preserved. Repeated migration application
is verified. Logical policy/source decisions can acquire new references while
physical PDF/native/OCR evidence is reused.

## Verification

```text
Author:      Ran 26 tests in 34.858s — OK
Independent: Ran 26 tests in 35.609s — OK
Parent:      Ran 101 tests in 165.002s — OK
```

Raw [author](d34-mixed-author-tests.txt),
[independent](d34-mixed-independent-tests.txt) and
[parent integrated](d34-integrated-parent-tests.txt) logs are retained. The parent
used the existing `rebuild.repair.run` isolated client, approved offline models,
private candidate PostgreSQL/S3 networks and these actual test modules:

```text
rebuild.repair.test_mixed_runtime
rebuild.repair.test_scan_runtime
rebuild.repair.test_verification_binding
rebuild.repair.test_verification_policy
rebuild.repair.test_verification_runtime
rebuild.repair.test_native_copy
rebuild.repair.test_header_policy
rebuild.repair.test_header_runtime
rebuild.native.test_pixel_vision
```

Provider fixtures exercise local HTTP/rendering boundaries; they are not evidence
of Qwen accuracy. The original official-scan digest has zero retained pixel-model
candidates in the independent isolation audit.

The tests advance isolated policies, so the parent subsequently reassessed the
real qualified DOU counterpart through the normal C → D1 → D2 and reviewed native
copy APIs. At native policy **24** / verifier policy **20**, it reuses physical
evidence, retains 190 preferred native words and 23 regions (18 supported,
five disputed), and creates zero further decisions on same-policy replay. The
[compact refresh receipt](evidence/d34-policy-refresh.json) preserves exact source,
run and qualification IDs; previous-policy receipts remain historical. A future
policy change still requires current reassessment, not trust in this old receipt.

All 18 pre-existing draft hashes and all 80 original local container states/PIDs
matched the turn-start inventory after verification. Originals and their history
were preserved. Strongest alternative considered: deduplicate only the persisted
payload. Rejected because the actual red test showed it still repeated OCR work.
