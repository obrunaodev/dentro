# D3.2a mechanical scan observations · 2026-11-17

**Accepted in isolation.** The parent reran the final alias suite:
`Ran 18 tests in 42.982s` / `OK`. The final shared-lease regression against
the earlier D2 and D3.1 stages returned `Ran 23 tests in 5.446s` / `OK`.
Independent scan review returned `Ran 18 tests in 79.259s` / `OK`; this remains
acceptance of pending observations only, not verified OCR literals or facts.

Implemented the approved partial child gate: persist exact-source OCR observations
and an immutable decision that leaves **every OCR-only word pending**. This is
command-line/backend functionality without a review browser or deployment.
Independent literal corroboration, last-resort vision and unresolved review remain
necessary for parent D3.2 verified text. No fact/catalog approval was added.

Iaia migrations 0047–0050 add shared OCR candidates, separate native/policy-bound
pending decisions, exact-request aliases and an indexed payload lookup; all were
applied to the isolated autonomous20261117 database.
Candidates retain raw strings/confidence/word boxes, source/page/render hashes,
requested/actual crop geometry and the inspected tools/configuration/traineddata
identity. PNG raster bytes are temporary; only their hash/mapping is persisted.
Original PDF/native candidates are unchanged. Runtime labels and expected sample
boxes are not used to make decisions.

The initial author handoff returned:

```text
Ran 16 tests in 20.720s

OK
```

The tests use genuine existing scan bytes through synthetic C transport, normal
D1 S3 promotion and D2 native checkpoints. The source fixture SHA-256 is
`05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`.
Its retained actual full-page OCR candidate contains 217 observations. Repeated
selection adds zero candidates/decisions and calls no OCR. Actual cold crop calls
exercise concurrent aliases; only one performs OCR and the second reuses it.
A separate cold full-page test proves explicit full-page/default selection shares
one physical call and one candidate. Warm-cache replay is distinguished from
at-least-once physical retries after uncommitted work.

Coverage includes accepted-native bypass before OCR/tool inspection; nonempty
unresolved native held unchanged; numeric/ordinal observations never accepted
even at confidence 100; foreign source/page, wrong raster mapping, hidden crop and
native-dimension mismatch rejected at the I/O boundary; source revocation during
OCR; global expiry before publication and after SQL candidate insertion; atomic
rollback/retry; ordinary S3 failure releasing its claim; bounded word reads; and
cached revocation. A separate synchronized two-connection test proves the shared
execution primitive cannot rotate a first claimant's live token on insert conflict.
The existing three-attempt global budget/history remain in force.

The exact test command uses the existing D2 runner:

```sh
python3 rebuild/extraction/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/iaia/app_password \
  --storage-network dentro-autonomous-20261117-d1_clients \
  --storage-credential-file /tmp/dentro-autonomous-20261117-1050/storage/clients/public.json \
  --storage-endpoint http://s3:8333 --storage-bucket b31-official-synthetic -- \
  -m unittest rebuild.repair.test_execution_lease rebuild.repair.test_scan_runtime -v
```

The [README](../../../rebuild/repair/README.md) records recovery/read CLI actions
and state meanings. The disposable client uses the existing pinned CPU-only image
`sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`,
read-only filesystem, one CPU/512 MiB and the isolated iaia/public-S3 networks.
No package, model download, GPU or existing service/configuration change occurred.
The profile includes selected `por`/`eng` traineddata manifest SHA-256
`223c2c1e68103d01d02d46fe1235b5210728cb8b9b09efa23ac177cf1b26c0a3`.
Tool/model inspection and OCR/canonical encoding happen outside SQL authority
locks. Current C observation/native policy and exact native candidate are rechecked
before atomic publication; the global token is checked again after writes.

The strongest alternative was confidence-based literal acceptance. The separate
[visual preflight](d32-ocr-preflight.md) shows incorrect `18º` at confidence
96.606270 while a correct process identifier scores lower. Raw values remain
unaltered and pending. This counterexample is not a production accuracy estimate.

Frozen implementation SHA-256 values at the initial 16-test author handoff:

| File | SHA-256 |
| --- | --- |
| `rebuild/extraction/execution.py` | `1c1397e8fd18147de807f923263dd4427ef2da68079d6b811538a02e2d182768` |
| `rebuild/repair/scan.py` | `c8ced1455b00e7d554f33a2a5a3bbd1755c2eedf64f6b69da1bece58060ae7af` |
| `rebuild/repair/scan_policy.py` | `67ead88d7d52b100db360907924980fcf7e8430145b92a0f62356671b17ff4c2` |
| `rebuild/repair/scan_read.py` | `81572d2382e468fa4b8744097f9a72966a8e59b5d47f62c9cf8a47472cc73f9f` |
| `rebuild/repair/scan_cli.py` | `2666bf5340ba29c2790c3ca324e936639f5526ba5758acee61af135798aebaea` |
| `rebuild/repair/test_scan_runtime.py` | `785884f2afbc4f81f59076af49312f4e208c3abafb515f0bfbd3ee3e4a1001e7` |
| `rebuild/repair/test_execution_lease.py` | `357239eab42ba07e13164986f18ac4f8baa1feb2bd34ddaddb7ec8956323a1fb` |
| `0047_ocr_candidate.sql` | `195cbc0dbd27ce2198a8f02c47f3284e90a3d1580c5d3a9c409ec67940c3d19f` |
| `0048_ocr_observation_decision.sql` | `17cfa430fdf449979b825e9fd65a736792b8292a79fdc12fc12267ad6ad19e16` |

Independent QA then passed `Ran 16 tests in 74.194s` / `OK` and found a narrow
additional precision alias: native dimensions `595.274123 × 841.914123` produce
pdfinfo/OCR dimensions `595.274 × 841.914` on this tool build. A default full-page
request and a valid explicit rounded rectangle can produce identical candidate
JSON under distinct logical request keys. Candidate uniqueness previously left
the second key uncached. An initial 17-test workaround bound IDs to request keys;
parent review rejected it because this duplicated identical payloads. Those
provisional rows remain immutable history and do not establish acceptance.
The corrected architecture keeps exact-request aliases separate from payload
identity, without guessing a rounding-based crop coercion. The exact-native
full-page tuple still normalizes to the default full-page key.

The superseded workaround's author run returned:

```text
Ran 17 tests in 35.938s

OK
```

The final alias implementation uses canonical runtime/candidate payload IDs for
new output and reuses an identical historical payload through an indexed
document/page/runtime query returning at most one row. Stored IDs are verified
against that row's own original key. It performs no history backfill or startup
scan, rewrites no existing IDs/decisions, and creates no third payload solely to
change identity format. A new request alias still requires its own current token
even when another request already stored the payload. Alias/decision/new-payload
publication is atomic and late-expiry fenced.

The corrected [author output](d32a-scan-observations-tests.txt) returned:

```text
Ran 18 tests in 48.464s

OK
```

The high-precision test derives a test-only page-box fixture from the scan and
proves one payload with two exact request references. It deliberately expires a
new alias after insertion while the payload already exists: the alias rolls back,
then an explicit retry succeeds and repeated selection runs no OCR. Physical
work repeated after that uncommitted attempt is counted separately from logical
deduplication. A separate historical-format fixture preserves its key-bound ID,
adds zero payloads, verifies against the row's own stored key, and replays through
the new alias without OCR. Provisional duplicates are not deleted or rewritten.

Final changed-file SHA-256 values, superseding only their earlier entries above:

| File | SHA-256 |
| --- | --- |
| `rebuild/repair/scan.py` | `a99502f082b3e3793fcaf629384fd60bbb1ef3b2744c3398b71d24e24c41f487` |
| `rebuild/repair/scan_policy.py` | `a234a02d0ac404bba46851ba158c2896caf69e3256205a96498444a1015d5318` |
| `rebuild/repair/test_scan_runtime.py` | `430df4a6fce1cc7448be9a2f7723171bb3cf91b1b73e2b568d8d546e95768135` |
| `0049_ocr_request_alias.sql` | `cc97bddbf35df3ea0fb07b45de96c826282394227ffa54aa23e871fc5da65f8b` |
| `0050_ocr_payload_lookup.sql` | `219377ff50d07db99a321aea0802ed1d669e01145d42ee1b3703263a5844221c` |
| Author output | `d21430a93b7cffa11ecafbc1882e5ef0f649d2872be3e1b65e2032139e971c44` |

Independent QA accepted the corrected mechanical/all-pending scope after
`Ran 18 tests in 79.259s` / `OK`, with no remaining blocking finding. The full
native OCR/profile suite independently returned `Ran 10 tests in 11.094s` / `OK`.
These independent results were reported through the review transcript, not the
author output file. Review confirmed separate payload/request identities and
source/token/late-expiry fences; all OCR-only text remains unverified.
