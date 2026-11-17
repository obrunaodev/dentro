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
