# D3.1 selective digital-table qualification

This iaia-only command qualifies one explicit digital page against persisted
current D2 native word evidence. It has no browser interface, OCR orchestration,
career/contest classification, fact/catalog approval or whole-page acceptance.

`qualify()` first checks the current D2 source observation and native policy.
It selects the exact native candidate and uses a layout cache key containing
document/page/full-page region, actual Docling version, fixed configuration and
verified model-manifest digest. Layout cache identity excludes source and policy.
A shared expiring execution lease coalesces cold layout work across source intents,
with the same three-attempt global budget and preserved history as D2. No model,
network request or large candidate hash executes while SQL authority locks remain
held. Existing offline models are mounted read-only; the adapter hashes them and
uses CPU-only/offline conversion controls.

The immutable layout candidate retains original/derived page hashes, page mapping,
model/tool provenance, tables/cells and explicit coordinate origins. The separate
qualification decision references the exact native/layout candidate IDs, current
native policy revision and qualification rule version. Before commit, D2 source,
policy and native-candidate selection are checked again. Original native words
are never replaced by Docling text or markdown.

The pure cell helper matches cell text only to actual native words geometrically
inside that cell on the same exact document/page. Only whitespace is normalized;
digits and case are exact. Cells receive `native_supported` or `pending` with
native word-order references. Pair associations additionally require distinct
nonmerged cells in the declared row and an actual overlapping native word band.
The min/max envelope of separated text lines cannot prove a row. Merged or
ambiguous associations remain pending. Unmatched cells do not erase independent
supported cells. Resource exhaustion returns bounded partial proof and compact
`pending_cell_ranges`, preserving the converted candidate for later review.

`status: qualified` means a versioned **partial cell proof was stored**. It does
not mean all cells, the table or any fact was approved. The CLI prints supported,
pending and pending-range counts. An operator can inspect the stored proof and
original candidates for later repair; no review browser or automatic fact update
exists in this slice. Model/qualification errors retain native evidence and a
bounded global-execution failure record; they do not silently approve output.

Iaia migrations 0044–0045 add one shared layout-candidate table and one immutable
qualification table. Migration 0046 permits rule 2 while retaining provisional
rule-1 proofs. Rule 2 is current; it fixes physical-row envelope ambiguity and
preserves partial proof on resource limits. Requalification reuses the same layout
candidate, with no new model call. Historical rule 1 is never rewritten or selected
as current by this module.

## Local candidate

Use the existing pinned CPU image and the parent's already verified offline
model directory/manifest. The disposable client uses 2 GiB, one CPU, 120 processes,
128 MiB temporary storage and only the new isolated iaia/public-S3 networks.
This is an iaia CPU fixture envelope, not qualification for the 1 GiB VPS.

```sh
python3 rebuild/repair/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/iaia/app_password \
  --storage-network dentro-autonomous-20261117-d1_clients \
  --storage-credential-file /tmp/dentro-autonomous-20261117-1050/storage/clients/public.json \
  --storage-endpoint http://s3:8333 --storage-bucket b31-official-synthetic \
  --models-root /tmp/dentro-autonomous-20261117-1050/models \
  --models-manifest /tmp/dentro-autonomous-audit-20261117-1050/docling-model-manifest.json -- \
  -m unittest rebuild.repair.test_runtime -v
```

For an already enrolled native run/page, replace the Python command with
`-m rebuild.repair.cli --run RUN_ID --page PAGE`. This is an explicit qualification
action; cache-first replay invokes no layout model.

The integration uses genuine EMATER fixture bytes and actual native/Docling page 2,
through synthetic C transport and normal D1/D2 persistence. Expected role/salary
labels are test assertions only, never runtime rules. The strongest alternative
was accepting a conversion's whole table or row ordinal. It was rejected because
successful conversion can repeat merged text or lose individual rows, and equal
model-row numbers do not prove physical alignment. Cross-page headers, OCR/mixed
pages, administrative review and catalog facts remain later D3/D4/E work.

## D3.2a mechanical scan observations

`scan.recover()` adds explicit recovery for a current D2 page with empty native
text. Accepted native text returns `native_bypass` before inspecting OCR tools or
running OCR. Nonempty unresolved native text returns `held_native_review`; no
OCR overwrites it. An unfinished native checkpoint returns
`native_checkpoint_required`. These are command-line/backend states only.

The operator selects a full page or bounded PDF-point crop. The worker rehashes
the actual D1 S3 PDF, runs the existing CPU Poppler/Tesseract adapter outside SQL
locks, and retains raw word strings, raw engine confidence, original-page boxes,
requested and actual pixel-rounded crop geometry, exact source/page/render hashes
and runtime identity. Rendered PNG bytes are temporary; their hash and mapping
are persisted. Full-page output must cover the requested full page, crop output
must round out the exact requested region, and dimensions must match current
native geometry within the documented pdfinfo/native decimal rounding interval.
An explicit rectangle equal to the native full page is normalized to the same
full-page adapter request/cache key, avoiding a second alias for identical output.

The immutable OCR cache key contains document/page/requested region and the
inspected runtime digest, including actual selected `por`/`eng` traineddata file
sizes and SHA-256 hashes. Its identity excludes origin/account/decision policy.
Request keys resolve through a separate immutable alias relation that retains
the exact requested region. Identical runtime/observation payloads share one
content-addressed candidate even when their request keys differ. A bounded-result
indexed document/page/runtime lookup can reuse an identical historical key-bound
payload, verifying its ID against that row's own stored key; no history backfill
or startup scan runs. Earlier immutable rows and decisions remain unchanged.
The approved runner uses the exact read-only CPU image documented for D2, so
installed tools/weights remain immutable during a run. One shared expiring lease
coalesces cold OCR work across aliases, with three global attempts and preserved
failure history. A second source/native-policy fence and late expiry check
atomically publish the candidate and a separate immutable observation decision.
Source revocation, stale tokens and SQL interruption publish no partial decision.

**Every OCR-only word remains pending independent literal support.** Raw engine
confidence is triage information, never a literal or semantic approval threshold.
The decision has `literal_verified: false`, `fact_approval: false` and an empty
`accepted_word_orders`; numeric/ordinal/geometry references aid later selective
review without silently correcting text. `observations_pending` means the raw
observations and this pending decision were stored, not that text was verified.
No literal-review browser, trusted corroboration worker, Qwen/GPU work or fact
publication exists here. Full D3.2 verified text remains an open parent gate.

Iaia migrations 0047–0050 add the shared OCR candidate, versioned pending
decision, request alias and payload-lookup index. Publishing a new alias requires
its own current unexpired execution token even when its payload already exists;
alias, decision and new payload writes roll back together on late expiry.
Using the D2 runner/network options above, the Python commands
are:

```sh
-m unittest rebuild.repair.test_execution_lease rebuild.repair.test_scan_runtime -v
-m rebuild.repair.scan_cli recover --run RUN_ID --page 1
-m rebuild.repair.scan_cli recover --run RUN_ID --page 1 --crop X0 Y0 X1 Y1
-m rebuild.repair.scan_cli read --run RUN_ID --page 1 --candidate CANDIDATE_ID --limit 200
```

The read command rechecks current source/native policy, returns at most 1000
raw words (default 200) and never runs OCR. Later independent literal support
requires a trusted review/worker boundary bound to exact source, render, page,
word references and policy; incoming accepted JSON is not implemented.

The strongest alternative was a confidence threshold that automatically accepted
OCR words. It was rejected because the actual scan's incorrect `18º` observation
has confidence above 95 while a correct process identifier scores lower. This
is a concrete counterexample, not population calibration. The pending boundary
preserves useful observations without claiming verified text.

## D3.2b independent pixel-verification mechanics

This backend/CLI path plans bounded regions automatically from a current OCR
candidate. Each target contains at most eight same-line words and 512 characters,
with a separate padded surrounding-context crop. One call handles four regions
by default, at most sixteen, and returns a finite word cursor. Individual region
decisions are durable resume checkpoints; replay reuses their public evidence.
Accepted native text bypasses provider inspection/invocation before OCR repair.
Held geometry/character bounds remain explicit gaps.

The configured trusted worker reads only actual target/context PNG pixels, never
OCR suggestions, confidence or expected fixture labels. Its immutable profile
binds runtime image/backend/version, model manifest/configuration/artifact hashes,
renderer, prompt and output options. Raw response, exact source/page/render hashes
and crop geometry survive as candidates, including unreadable/rejected responses.
Request aliases retain exact requested rectangles separately from physical
pixel/output payload identity. Source/native/verifier-policy checks and a global
expiring token fence atomic candidate/alias/decision writes; late expiry and SQL
failure publish no partial support. No expensive rendering, provider invocation,
candidate encoding or hashing runs while authority locks are held.

Exact character alignment permits only whitespace token boundaries. Case, accents,
digits and ordinal markers remain distinct. Equal-length aligned tokens can
support exact character ranges while disputed characters retain independent
alternatives by raw-response offsets. Ambiguous token counts/lengths remain
pending. Originals are never corrected in place. This does not approve a whole
page, row association, salary fact or catalog entry.

Current support is the bounded union of **all** overlapping proofs under the
current native/verifier policies. A contradiction dominates support; an earlier
unavailable attempt cannot override later actual proof. The reader considers at
most 64 proofs and 4096 target characters; overflow returns `unknown_budget`
without supported ranges. The small union runs inside the existing policy-lock
transaction, so an opposed writer waits until the read snapshot is complete.
Results are `read_time_evidence: true`, `write_capability: false`; a future fact
writer needs its own fresh fence. Metadata pagination uses the composite
`(start_word, end_word, decision_id)` cursor, retaining overlapping variants.
Evidence-by-ID also returns the authoritative current union; a single candidate
alignment cannot hide another current dispute. Reads perform no model work.

Migrations 0051–0055 add verifier policy, immutable candidates, exact request
aliases and versioned span decisions. Migration 0056 was applied before storage
sizing review, then rejected for application use: its character table remains
empty and unused, with no per-character projection writes. It is not an active
feature. Migration 0057 adds the ordered current-scope index after actual EXPLAIN
showed a sort with the previous unique index. No applied migration was rewritten
and no destructive cleanup ran.

Using the D2 runner/network options above, normal commands are:

```sh
-m rebuild.repair.verification_cli read --run RUN_ID --page 1 --ocr OCR_CANDIDATE --limit 16
-m rebuild.repair.verification_cli evidence --run RUN_ID --page 1 --ocr OCR_CANDIDATE --decision DECISION_ID
-m rebuild.repair.verification_cli retry --run RUN_ID --page 1 --ocr OCR_CANDIDATE --provider-config PRIVATE_CONFIG --after-word 0 --expected-lifetime COUNT --reason REASON
```

The D3 read and evidence commands inspect retained character support. The legacy
retry command still grants a finite budget to the exact D3 region when an
operator supplies a reason and matching lifetime counter. Fresh configured
pixel work uses the D4-B intent worker below.

Core mechanics tests use actual isolated PostgreSQL/S3/Poppler/Tesseract plus
synthetic provider I/O or a local HTTP stub with actual PNG rendering. Their PDFs
carry unique test comments so synthetic support cannot qualify the unchanged
official scan. These tests do **not** establish real Qwen corroboration. Actual
independent pixel verification or a qualified same-act official native counterpart
remains required to close D3.2; no GLM
substitution, GPU inference or running-service change is included here.

The strongest storage alternative was one SQL row per character. It was rejected
because repeated derived rows would grow unnecessarily; bounded range union
retains immutable proof history and fails closed when its budget is exceeded.

## D3.2c reviewed official native counterpart

`native_copy_store.qualify()` adds a separate proof kind for an independently
acquired official native document. It does not impersonate a pixel/model provider.
Both inputs must have current C/D1/D2 provenance; the counterpart must have an
accepted native checkpoint, a different document digest, and a current
`qualified-direct-pdf-v1` source backed by its exact C2 qualification. A handoff-only
copy cannot mint this proof kind. It is disclosed as reviewed direct acquisition,
not notice-link discovery.

Same-act association is **reviewed internal input**, not an automatic national
classifier or a public accepted-JSON endpoint. Its bounded evidence cites original
word references and full-containment boxes, exact publication fields with separate
act/publication dates and printed/PDF pages, and unique ordered start/body/identity/
stop anchors. Stop anchors end both memberships, excluding later headings even
when a larger box would fully contain them. Every publication field has its own cited scan and copy positions;
act dates must be inside the selected act. Current C2 act/issuer metadata must
occur inside the native act, with the act title represented by the reviewed
title/identity anchors. Metadata date formatting never normalizes literal support.

Explicit membership handles interleaved extraction order. Full containment and
stop anchors exclude partially overlapping next headings; no coordinate transform
between the web-print scan and certified multi-column page is assumed. Before
the start/title, only the exact issuer-header references proven from current C2
metadata may be included; unrelated preceding acts are rejected. Between
unique anchors, only equal-length token sequences receive direct character links.
Unmatched/reflowed segments remain pending. Digits, accents, case and ordinals
remain exact; OCR is never corrected in place. The original official native
words/coordinates are available directly as the preferred literal source, with
their own document/page/origin citation. This proves no whole page, row, salary
fact, career or catalog admission.

Migrations 0058–0059 retain the immutable reviewed qualification and native-copy
span decisions. A qualification has a one-way withdrawal control with reason/time;
its original payload stays unchanged. Work takes the stored qualification ID, and
revoked IDs cannot reactivate through retry or a global verifier-policy change.
Current qualification, both source/native contexts and verification policy are
fenced again before atomic proof writes and reads. Source guards use the existing
global native-policy lock and deterministic source order. No new model extraction
is needed for qualification/replay; both underlying page extractions retain D2's
lease/checkpoint protections.

Native-copy work groups at most eight OCR words and 512 characters per region.
An oversized valid word returns `held_character_bound`, advances the finite
cursor and keeps its original pending evidence; independent good regions still
checkpoint. Oversized counterpart transcripts remain unresolved without deleting
the native word references or aborting surrounding work.

The shared reader includes native-copy and pixel decisions in **one combined
64-proof budget**, not one budget per kind. Opposed proofs remain disputed;
overflow remains unknown. Evidence-by-ID returns the current union and explicit
native source references rather than a fabricated model profile. Preferred-source
reads are separately paginated, default 32 and maximum 64 native words.

Normal commands, using the same D2 runner options, are:

```sh
-m rebuild.repair.native_copy_cli qualify --scan-run SCAN_RUN --ocr OCR_ID --copy-run COPY_RUN --review PRIVATE_REVIEW
-m rebuild.repair.native_copy_cli work --qualification QUALIFICATION_ID --max-regions 4
-m rebuild.repair.native_copy_cli preferred --qualification QUALIFICATION_ID --limit 32
-m rebuild.repair.native_copy_cli revoke --qualification QUALIFICATION_ID --reason REASON
```

The owner-only review file contains source references and reviewed context, never
an accepted flag or copied transcript that could replace source evidence. The
certified collector fixture has its own source/hash sidecar; tests distinguish
the scan's fixture transport from the counterpart's normal C2/direct/D1/D2 path.
Counterpart fixtures use unique test publisher/route keys and the accepted current
CNJ/TRF4 C1 snapshot; retained-response transport is disclosed separately from the
actual independently fetched source workflow. The existing pypdf CFF-font warning
is retained without installing a package; literal positions/text use Poppler.
The strongest alternative was fuzzy cross-document alignment. It was rejected:
direct native evidence and uniquely bracketed exact links preserve useful text
while retaining ambiguous regions and disagreements explicitly.

## D3.3 adjacent-page header evidence

`header_store.qualify_headers()` selects two adjacent pages of the same current
D2 document and reuses the existing global layout cache and cell qualifications.
Only exact native-backed header literals in unique physical slots receive
automatic correspondence. The scope records both selected original-page tables
and header rectangles; it does not assert automatic table identity. A leaf must
have one actual native word band, exact text/references, and no shared word or
conflicting physical slot with another assessed leaf. Merged, fused, changed,
unmatched or over-budget headers remain pending. The observed EMATER
`Vagas PCD` cell has two physical bands and remains pending despite Docling's
single-column span. No parent/child header hierarchy, row/salary inheritance,
whole table or semantic fact is approved.

Unlike labels can form a **physical column correspondence only** when exact
repeated anchors bracket both columns and the complete selected table inventory
has no intervening cell/native band at either page boundary. Pending cells are
included in that inventory. The worker never joins unlike strings automatically.
A separate trusted internal review can attest the split boundary by binding
the exact stored document/pages/native/layout/cell qualifications, region scope,
native references and geometry. The owner-only review file contains
`kind: reviewed_split_header_boundary`, `reviewer`, `reason` and the exact
`review_binding` returned by the reader; it contains no accepted flag or supplied
transcript. This is explicitly reviewed provenance, not automatic association.
Its one-way withdrawal keeps the original proof/review and cannot be reversed by
replay. Automatic repeated-literal links remain separate from reviewed continuity.

Migrations 0060–0061 store bounded header proofs and independent review metadata.
Provisional rule-1 proofs are retained; current rule 2 withholds overlapping
native leaf memberships and conflicting physical slots. No page/candidate payload
is duplicated. Current source, native policy and exact cell selections are checked
before work, again before atomic proof/review publication, and at every read.
SQL failure publishes no partial proof. Reads return bounded evidence only and
perform no conversion; they are read-time evidence, not a future write capability.

Use the existing layout runner above with these commands:

```sh
-m rebuild.repair.header_cli work --run RUN_ID --left-page 2
-m rebuild.repair.header_cli work --run RUN_ID --left-page 1 --fragments LEFT_CELL RIGHT_CELL
-m rebuild.repair.header_cli read --run RUN_ID --header HEADER_ID
-m rebuild.repair.header_cli review --run RUN_ID --header HEADER_ID --review PRIVATE_REVIEW
-m rebuild.repair.header_cli revoke --header HEADER_ID --reason REASON
-m unittest rebuild.repair.test_header_policy rebuild.repair.test_header_runtime -v
```

This is backend/CLI functionality with no browser review interface. Integration
uses actual EMATER pages 2–3 and native/layout/cell references through explicitly
retained-byte C transport and normal D1/D2 storage. Those pages repeat full
headers; they are not claimed to contain physically split header text. The
positive split-boundary case is a clearly labelled synthetic two-page PDF and
layout I/O fixture with separate reviewed provenance. Replay creates no new
layout candidate/proof. Source/policy withdrawal and review revocation withhold
current evidence without removing immutable history.

The strongest alternative was automatically joining unlike labels because two
neighboring columns match. It was rejected because a changed header can occupy
the same physical slot. Unsupported groups remain pending.

## D3.4 bounded mixed-page recovery

`mixed.recover_region()` processes one explicit unresolved PDF-point crop from
a current accepted-native or empty-native checkpoint. Accepted native words are
preserved; the old scan command's `native_bypass` does not mean that all page
content is complete. Nonempty unresolved native checkpoints remain held.
Image requests cite an actual placement and must pass the frozen image planner's
source, clipping, geometry and native-disjoint checks. Unrequested images,
including decorative logos, do not trigger OCR automatically. Explicit uncovered
requests use the frozen CPU producer's inward native masks, keeping original and
derived render hashes, exact native references and per-mask overlap uncertainty.
Native boxes never prove exclusive ownership of the pixels below them.

One immutable requested intent is stored **before** heavy planning/claim. The
same small ledger retains physical-claim keys/counters and each held, failed or
completed outcome; it contains no PDF, copied native words or OCR payload.
After a killed worker, bounded `pending` discovery and `resume` use that stored
request without requiring the caller to reconstruct its crop. Source/native
policy and runtime drift withhold stale requests. This is a decision ledger and
explicit worker command, not a second queue or automatic background scheduler.

The worker reuses the existing global execution leases, OCR content-addressed
payloads, request aliases and observation decisions. Ordinary image OCR shares
the exact scan physical key, crop normalization and full-page alias, so entering
through scan and image recovery invokes the same physical work once. The image
plan remains separately source-fenced authority. Masked work additionally binds
the exact native candidate, mask recipe and token policy 2. Request metadata is
separate from payload identity; identical runtime/output bodies are reused.
Provisional isolated image-key rows are retained without a history backfill.

Candidate, alias, pending observation and region outcome publish atomically after
the current source/native and exact unexpired token checks. Ordinary failures
retain reasons and finite global counters; a third failure or expired third
claim is nonrunnable. Pending discovery excludes it, and resume checks the current
lease before expensive planning. A later trusted reset is honored; no mixed
operator reset API is implemented. An image planning I/O failure is a durable
hold for that method/request, with no re-planning reset API. The same crop remains
eligible for an explicit uncovered-method request; no whole page is rejected.

Every recovered OCR observation starts pending independent literal support.
Oversized tokens retain their full UTF-8 length/hash, confidence and geometry as
held descriptors; neighboring usable words retain original TSV-order mappings.
The independent verifier splits at those source gaps and never receives native
overlap words. An exact current `--region` decision is required for mixed
verification work/retry/read; cached payload alone grants no authority. Provider
input is always original source pixels, not the masked OCR image or hypothesis.
The current bounded proof union also withholds overlap references. Native-copy
counterpart qualification remains scan-only in this slice. No recovered word
approves a page, table, hierarchy, salary fact or catalog entry.

Migrations 0062–0064 add the bounded region ledger, allow pending observation
rule 2, and permit the pre-work requested intent without rewriting applied SQL.
Bounded readers paginate words and held-token descriptors separately. This is
backend/CLI functionality with no browser interface. Using the existing D2 CPU
runner/network options:

```sh
-m rebuild.repair.mixed_cli work --run RUN_ID --page 1 --kind image --placement 0 --crop X0 Y0 X1 Y1
-m rebuild.repair.mixed_cli work --run RUN_ID --page 1 --kind uncovered --crop X0 Y0 X1 Y1
-m rebuild.repair.mixed_cli pending --run RUN_ID --limit 20
-m rebuild.repair.mixed_cli resume --region INTENT_ID
-m rebuild.repair.mixed_cli read --run RUN_ID --page 1 --region REGION_ID --limit 200
-m rebuild.repair.mixed_cli read --run RUN_ID --page 1 --region REGION_ID --held-tokens
-m unittest rebuild.repair.test_verification_policy rebuild.repair.test_mixed_runtime -v
```

Tests use actual isolated PostgreSQL/S3 and CPU Poppler/Tesseract with clearly
synthetic mixed/vector/bitmap PDFs, TSV failures and verifier I/O. They cover
partial progress, real subprocess death after claim, fresh-worker discovery,
canonical scan/image reuse, concurrent mirrors, stale source/policy/lease and
SQL rollback. Synthetic independent support does not qualify Qwen or verify real
recovered literals. Production semantic interpretation and any remaining
independent corroboration stay separate gates. The strongest alternative was
treating native extraction as page completeness; it was rejected because usable
native headers can coexist with uncovered vector/image text.

## D4-A deterministic readiness and durable pixel inputs

`vision_store.assess_gap()` records one immutable, exact-source readiness snapshot
before any vision work. It accepts references to persisted OCR words, an empty
OCR physical region, a mixed-method failure, a cell or a header; incoming text,
accepted flags and exhaustive-search assertions are not inputs. Original source,
native and verification policies are checked again at publication and read.
Immutable OCR payload hashing occurs outside authority locks; the current bounded
character union and scoped native-copy references use the existing guards.

The four dispositions have distinct meanings:

| State | Meaning and handling |
| --- | --- |
| `deterministic_supported` | Current character proof or exact mapped official native evidence already supplies the literal; vision is skipped. Original OCR disputes remain visible beside preferred native references. |
| `literal_unresolved` | A current literal gap can have future pixel input stored. An ordinary scan needs neither human review nor Docling merely to reach this state. |
| `structural_pending` | Cell/header relationships or selected native/mask ownership remain uncertain; a transcript would not settle that question. |
| `engineering_pending` | An actual method prerequisite failed, scope/size is unassessed, or current native sources conflict. Preserve the specific references/reason and continue independent work. |

Known official-copy lookup is explicitly limited to registered current
qualifications for this scan, not a claimed national search. Every selected word
must have a reviewed pair before a native source covers the whole gap. All
relevant current mappings are compared per word, including partial qualifiers;
equivalent mirrors coalesce and contradictory literals remain pending with cited
alternatives. No qualification covers another act merely by sharing the page.

Mask ownership is local to the selected words or explicit empty target. Unrelated
header masks and surrounding context do not block clean body text. For an empty
target, current native boxes are checked even when a subpixel box produced no
mask. Empty OCR has zero word references and its exact observed physical crop;
there is no fabricated word 0. Both target and context retain the existing
two-million-pixel crop budget. An A4 empty full-page target therefore needs a
current bounded deterministic crop before a pixel request can be formed.

`request_pixel()` stores only exact input/profile metadata. Profiles come from
the configured trusted worker's `profile()` boundary and mean configured identity,
not runtime admission or measured accuracy. Inputs contain word references and
target/context geometry, not copied OCR strings, PNGs or PDF bytes. Physical keys
reuse the existing pixel cache identity across source aliases and policy revisions.
Every assessment, input and read explicitly has `dispatch_authorized: false`.
These metadata operations leave lease reservation and model dispatch to D4-B.

Migrations 0065–0066 retain assessments and immutable pixel intents. Bounded
`pending` discovery returns current source/policy metadata for one profile and
marks readiness as requiring refresh; it is not a dispatch capability. An
assessment survives a crash before intent commit, and a committed intent can be
read/resumed by ID without reconstructing its crop. Reads recheck deterministic
evidence and perform no model, rendering or gateway call. This is backend/CLI
functionality, with no browser, admission, review-case or correction interface.

Using the existing layout runner for the actual cached cell/header fixtures:

```sh
-m unittest rebuild.repair.test_vision_runtime -v
-m rebuild.repair.vision_cli assess --run RUN_ID --page 1 --gap REFERENCE_ONLY_JSON
-m rebuild.repair.vision_cli assessment --assessment ASSESSMENT_ID
-m rebuild.repair.vision_cli request --assessment ASSESSMENT_ID --provider-config PRIVATE_CONFIG
-m rebuild.repair.vision_cli pending --run RUN_ID --profile PROFILE_DIGEST --limit 20
-m rebuild.repair.vision_cli resume --intent INTENT_ID
```

Tests use real isolated PG/S3/Poppler/Tesseract evidence with disclosed synthetic
transport, TSV and SQL-read boundaries. They test scope and conflict handling,
including an opposed-literal SQL-I/O fixture, not a claimed real publisher correction,
empty/subpixel geometry, mirrored identity, withdrawal, and actual subprocess
death before and after intent commit. They qualify no real Qwen endpoint or model
answer. Pixel reservation/backoff/dispatch is D4-B, cited review/correction is
D4-C, and actual Qwen quality remains open. The strongest alternative was treating
every pending layout question as missing text; it was rejected because literal
transcription cannot prove row ownership or header hierarchy.

## D4-B exact pixel admission and dispatch

```sh
-m rebuild.repair.verification_cli work --intent INTENT_ID --provider-config PRIVATE_CONFIG
-m rebuild.repair.verification_cli retry --intent INTENT_ID --provider-config PRIVATE_CONFIG --expected-lifetime COUNT --reason REASON
-m unittest rebuild.repair.test_vision_dispatch -v
```

The backend worker rechecks the current deterministic gap, official source,
native and verifier policies, and configured profile. PostgreSQL reserves the
existing physical-key execution lease without spending an attempt. Equal
document, page, target, context and profile share the lease across source
aliases. The worker reads verified PDF bytes, renders the two bounded PNGs on
CPU, and sends only the fixed prompt and rendered pixels for transcription.

The owner-only configuration contains `endpoint`, trusted `pins`, `admitted`,
`keep_alive_seconds` and `deadline_seconds`. `admitted` enables gateway checks.
The private gateway provides pinned runtime metadata and two operations.

- `POST /dentro/admission` takes `version: 1` and a `binding` with the exact
  intent, physical key, source digest, page, profile digest, lease UUID and
  rendered request and image digests. A capacity receipt echoes the binding,
  sets `started: false`, and returns `decision: busy` or `held` and a
  `retry_after_seconds` from 5 to 300. The worker persists the reason and due
  time with zero charged attempts. A missing, malformed or unreachable gateway
  produces a separate `unavailable` result with a 30-second retry delay.
- To admit a request, the same endpoint returns `decision: admitted`, the same
  binding, `started: false`, a short-lived one-use `permit`, and
  `expires_in_seconds` from 1 to 30. `POST /dentro/chat` receives the bounded
  Ollama request and carries `X-Dentro-Permit` and `X-Dentro-Request-Id`.
  The gateway must atomically consume the permit for that request, validate
  both image digests and pinned runtime, and hold capacity for its execution.
  It returns a bounded Ollama result or the exact explicit refusal envelope
  `{"outcome":"refused","model":"<pinned model>"}`. A valid null transcript
  reports unreadable or uncertain pixels.

Migration 0067 records the latest admission wait and each charged dispatch.
Before the chat call the worker commits the attempt and an unknown outcome.
A crash, disconnect or HTTP 503 after the charge retains that attempt. PostgreSQL
caps the original budget at three attempts. An operator can grant another three
attempts to that exact exhausted intent using the observed lifetime count and a
recorded reason. A successful, unreadable, refused
or invalid response ends inference for the physical key. A result has an
auditable `dispatch_token` for the originating attempt. Current source, policies
and lease token fence publication of a raw candidate. The worker provides no
factual approval or browser interface.

Runtime checks use a local permit-consuming HTTP fixture, actual CPU rendering
and isolated PostgreSQL. Live deployment still requires an admission gateway
that coordinates all GPU consumers, qualified model and projector pins, and
measured capacity and extraction accuracy.
