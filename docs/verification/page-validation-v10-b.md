# V10-B — Official Diário evidence and remaining source-recipe gates

**V10-B is not finished.** The official source-to-PDF evidence is now captured and reproducible. The current production parsers cannot pass the calendar and act/annex ownership gates. No source has been approved, enabled or counted as covered, and V10-C must not start yet.

Started 2026-11-10 at 20:20:08 -03; deadline 21:05:08 -03. Work is isolated on `codex/page-validation-v10-b`, based on A2 commit `147caf1`. Only a new manifest, source-recipe tests and this receipt are changed. No production parser, protected draft, database, GPU service or deployment is modified.

The V10 preflight explicitly limits B to evidence/recipe verification and says to stop and produce a bounded general-parser repair task if existing parsers cannot express the boundaries. This receipt follows that condition rather than inventing ownership or marking a reader ready.

## What was verified

### Institution → official publisher → historical edition

The [institution homepage](https://www.tce.mg.gov.br/) links to the [Diário Oficial de Contas portal](https://doc.tce.mg.gov.br/). The portal describes itself as the institution's official publication channel. Both original HTML responses are retained privately, with SHA-256, byte count and exact byte-offset evidence in the manifest.

The portal's own JavaScript declares `Home/BuscaCalendario/` with month/year parameters. A request for September 2025 returned **22 edition cells**. The September 9 cell contains the literal call:

```text
AbreDiario('/Home/ViewDiario/2025_09_09_Diario.pdf');
```

The same captured response defines that function as opening its URL argument. This is observed publisher behavior, not a guessed download route. Both form-encoded POST and the existing production request builder's JSON POST returned exactly the same calendar bytes:

```text
99742114ecc690b775453a1ed751036e9fdb1eb177ff7c1dd2eebbd8b2b012cf
```

The public calendar response is embedded, compressed, in `page-validation-v10-b-source-manifest.json`. The full institution/portal responses contain anonymous request tokens, so they remain in the private evidence directory rather than being committed. Cookies and token values are not included in the manifest. The committed authority excerpts are bound to the original full-response SHA-256 and byte offsets.

A fresh download of the [official edition](https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf) matches the existing original exactly:

| Property | Verified value |
| --- | --- |
| Edition | 3536, September 9, 2025 |
| Physical pages | 69 |
| Bytes | 992,491 |
| SHA-256 | `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936` |

### The opening and detached annex have real ownership evidence

Physical pages 1, 22, 62 and 67 were rendered and inspected. The original PDF's text and annotation destinations were independently read with the existing Poppler/pypdf tools.

- **Page 22:** an unrelated municipal audit precedes the Presidency section and opening edital. The edital heading and its date span multiple lines. The preceding audit cannot be included merely because it is on the same page.
- **Page 62:** the opening edital ends before the next administrative section. Its final reference says to see the annex for edital 01/2025.
- **Pages 62–66:** other publications intervene. The annex is not adjacent to the opening act.
- **Page 67:** a Presidency heading introduces the annex for edital 01/2025; the schedule continues on later pages.
- **Decisive evidence:** two `/Dest` link annotations in the page-62 reference both point to **physical page 67** of the same SHA-verified PDF. The test resolves the actual indirect page objects rather than trusting a prewritten page number.

The annotation rectangles, target coordinates and exact labels are in the manifest. A real PDF link plus its act/label context can establish the relationship; taking whichever act was processed most recently cannot.

These observations establish source evidence, not new authoritative extraction decisions. The original page text and PDF are not committed or silently treated as accepted by the ingestion pipeline.

## Exact production limitations reproduced

| Gate | Actual local production-code result | Consequence |
| --- | --- | --- |
| Calendar URL extraction | `parse_html` with a validated typed reader returns 22 records, **one distinct URL and zero PDF URLs**. All anchors use `href="#"`; the real file is in `onclick`. | A source can look populated while no edition file is discovered. |
| Historical month traversal | `validate_source` rejects `date_partition="month"` with `Unsupported date partition`. | The proven September sample is not a bounded five-year monthly enumeration recipe. |
| Multiline act identity | `advance_acts` applies the start regex to each line separately. It buffers an already-started act, but not an incomplete heading across lines/turns. | A split identifier/year/issuer can remain unrecognized. A more permissive regex does not restore missing context. |
| Detached/foreign annex | `_consume_line` appends non-starting lines to the current open act. It has no annex-reference or PDF-destination semantics. | An annex after another act, or an annex for another notice, can enter that act's excerpt. |

Relevant existing code: `backend/collectors/listing_records.py` (`_record` always reads `href`), `backend/collectors/source_config.py` (`_listing_mapping` supports only daily partitioning), and `backend/app/ingestion_acts.py` (`advance_acts`, `_consume_line`).

A broad regex, browser rendering alone or a better Qwen transcription does not supply these missing relationships. The calendar's rendered anchors still use `#`; the PDF ownership issue is a separate segmentation/provenance problem.

## Tests and how to read their result

Actual command in the existing CPU image:

```sh
docker run --rm --cpus=2 --memory=2g \
  -v /private/tmp/dentro-page-validation-v10-b:/app:ro \
  -v /private/tmp/dentro-v10-b-evidence:/evidence:ro \
  -w /app -e PYTHONPATH=/app/backend:/app/backend/tests \
  -e DENTRO_V10B_EVIDENCE_DIR=/evidence \
  --entrypoint python dentro-ingestion-v2-cpu:test \
  -m unittest test_page_validation_official_recipe -v
```

```text
Ran 13 tests in 0.222s

OK (expected failures=4)
```

**This is nine passing evidence/safety checks and four known failing release assertions, not a passed V10-B gate.** The four `expectedFailure` tests preserve the desired behavior for subsequent repairs; remove each marker only when its implementation passes. A fixed assertion becomes an unexpected success until its marker is removed, making the pending gate visible.

Passing checks cover capture integrity, actual calendar/PDF membership, JSON request construction, disabled/unapproved manifest state, explicit month rejection, unrelated audit/repeated-header exclusion with a complete synthetic heading, unreadable-page safety, original authority excerpts and actual PDF annotation targets.

The failing gates cover literal calendar URLs, a multiline heading across a page turn, an intervening act before an annex, and an annex referring to another notice. Synthetic act fixtures isolate segmentation and do not insert real accepted page decisions or catalog rows.

No live crawler or bare-metal database was inspected in this task. These are reproducible local calls to production parser functions plus newly collected public evidence.

## Small repair cards

The listing lane (B1/B2) and act lane (B3/B4) are independent until B5. Keep related cards with the same implementer. No subagent is required for this receipt; future parallel delegation should be requested explicitly.

### B1 — Configured literal-event edition links — 45 minutes

**Own:** typed HTML reader, its configuration validation and narrowly related tests; retain source URLs/callback names as configuration/evidence.

1. Add a declarative way to read an observed literal URL argument from a configured element attribute/callback.
2. Parse one exact static quoted argument; never execute JavaScript or accept concatenation, nested calls or additional statements.
3. Resolve it against the source origin and enforce existing host/path/content restrictions.
4. Bind the edition's observed day/month/year and actual URL. Do not synthesize an unobserved file path or classify `#` as a publication.
5. Use the calendar's observed function body and capture hash as recipe evidence. Keep this general: no host, institution, date or callback-name conditional in production code.

**Acceptance:** the recorded September response produces exactly 22 distinct official PDF edition URLs, including the exact SHA-verified original; unsafe/external/ambiguous events and navigation links produce no admitted publication. The existing `test_gate_calendar_reader_must_recover_each_literal_pdf_url` passes without `expectedFailure`. Add negative parser/configuration tests at the I/O/data boundary.

**Stop:** ambiguous callbacks remain unresolved. Do not introduce a broad browser/GPU dependency or guess routes.

### B2 — Bounded monthly acquisition — 30 minutes, after B1

**Own:** configured date partition/cursor behavior and tests in the listing lane.

1. Add explicit monthly partitions over the requested catalog window, using existing request templating and source ownership fences.
2. Preserve/checkpoint the cursor across month/year transitions and retries.
3. Issue each month once per required sweep; do not request the same monthly calendar once per day.
4. Preserve the configured five-year bound and reject unbounded/inverted ranges.

**Acceptance:** year rollover, leap-year February, partial boundary months, crash/retry resumption and duplicate suppression pass; the chosen original month is included once. Replace the explicit unsupported-month characterization with positive monthly-partition tests. Source readiness still remains false until the remaining recipe checks pass.

**Stop:** no all-history brute-force request loop or institution-specific calendar code.

### B3 — Bounded multiline headings and section ends — 45 minutes

**Own:** act-state parser, boundary configuration and regression tests. Inspect current selected-page reading-order contracts before changing them.

1. Retain a small, explicit heading-candidate buffer across lines and finite page batches, preserving original page/line locators.
2. Confirm issuer/identifier/date from the configured heading structure; preserve year/context rather than accepting an ambiguous truncated heading.
3. Exclude the preceding audit and repeated journal headers. Respect a proven next-section/act boundary on page 62.
4. Fail unresolved when an intervening unreadable page, conflicting issuer or unavailable reading order prevents proof. Do not weaken OCR/page validation or concatenate unrelated columns.

**Acceptance:** the existing multiline gate passes without its marker; page-22 opening boundaries exclude the audit; page-62 boundaries exclude the following section. Add same/different issuer, repeated header, page-turn and conflicting/incomplete-heading cases. Keep existing unreadable-page and complete-heading tests passing.

**Stop:** a page-wide ownership assertion or unbounded lookbehind is not a solution. Record unresolved boundaries with their locations.

### B4 — Digest-bound PDF destination → annex relationship — 45 minutes, after B3

**Own:** a bounded CPU metadata/evidence reader and act/annex relationship integration; use the existing provenance mechanisms after inspecting their contracts.

1. Read same-document internal PDF destinations against immutable original bytes; support the observed direct `/Dest` form, and explicitly classify unsupported/ambiguous action forms.
2. Bind source page/rectangle/reference label and target page/label to the same document digest and current act boundaries.
3. Match the reference to the target's notice/issuer context uniquely; allow intervening unrelated publications.
4. Keep the annex as a separately located unit related to its actual parent. Do not append it to the last open unrelated act.
5. Reject mismatched notice, wrong issuer, missing reference, ambiguous/multiple destinations, revoked evidence and altered bytes. External actions do not automatically authorize a new fetch.

**Acceptance:** the actual page-62 links resolve to page 67 and relate its schedule to the opening act; both detached/wrong-notice `expectedFailure` markers can be removed. Add PDF destination/rectangle bounds, changed-byte, ambiguity and multi-page-annex tests. Preserve all existing validation/source authority checks.

**Stop:** adjacency, matching number alone, a supplied page number or an agent's opinion cannot grant ownership.

### B5 — Close the official source recipe — 30 minutes, after B1–B4

**Own:** the isolated manifest/receipt and source-recipe acceptance tests.

Replay the pinned authority/calendar/edition captures through the real reader and the general boundary/relationship behavior. Verify exact PDF URL/date/digest and opening/annex provenance; remove only the fixed failing-gate markers. Record the actual verified reader configuration/revision and qualification receipt using the normal workflow, not setup SQL. Keep coverage/cutover false until every required check succeeds. Require the two private-original evidence checks to run, not skip, for the gate.

**Acceptance:** all recorded source-recipe tests genuinely pass, with no expected failures and no skipped private evidence checks; no invented catalog rows/ownership; manifest integrity is reproduced. Only then proceed to V10-C's full current-policy 69-page pipeline replay. Production activation remains a later phase.

## Alternative considered

Rendering/clicking the calendar with a browser was the strongest alternative. A configured literal reader is preferable for this observed protocol because the callback exposes static public URLs and its request already works without a browser. A browser fallback can remain available for genuinely dynamic sites; it does not repair missing act/annex ownership semantics.

## Files and retained state

- `docs/verification/page-validation-v10-b-source-manifest.json`: verified URLs/hashes, embedded public calendar, disabled candidate configuration and original PDF destination evidence.
- `backend/tests/test_page_validation_official_recipe.py`: nine passing evidence checks and four deliberately visible unresolved release assertions.
- This receipt: exact limitations and bounded repair cards.

Private original responses/PDF/renderings remain under `/private/tmp/dentro-v10-b-evidence` (directory mode 0700). The committed manifest contains neither the full PDF nor anonymous request tokens. Other drafts and all services are unchanged.
