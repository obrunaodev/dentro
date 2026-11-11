# V10-C process review and bounded repair plan

## Status and scope

Review only. No implementation edits, source activation, live model calls or shared service changes. Base aee5e5b, isolated worktree /private/tmp/dentro-page-validation-v10-c. Earlier drafts remain unchanged. Findings derive from source inspection and actual PostgreSQL selections in ingestion_a3fafa7e681b4315b994991acca5fbd0. V10-C remains blocked.

## Confirmed root cause

Selected physical page62 is layout text. Its section heading is line15: `## Secretaria-Geral da Presidência`. The configured section_end_pattern matches only `^Secretaria-Geral da Presidência$`. ingestion_acts._heading_line applies fullmatch to line.strip(), which removes whitespace but not Markdown heading syntax. B5 preferred retained vision/plain text and matched the section; CPU-first V10-C selected valid layout text and missed it. Text quality validation correctly accepted the content; structural parsing incorrectly depended on its serializer representation.

After missing the section, _consume_line keeps appending lines to the open edital. At page67 _annex_line closes the open act with confirmed=True when end_pattern is absent, reason next_annex. _close_act requires issuer/native_id but no independent closing-boundary proof. The result is marked boundary_confirmed despite containing unrelated intervening publications. Initial lines of page67 can enter the parent before the annex line is recognized, so the parent and annex can share a page without proving disjoint spans.

Controlled reproduction: read actual selected candidates/decisions, run advance_acts over the original pages. Output:

    original [('1/2025', 22, 67, 'next_annex', True)]
    diagnostic-heading-only [('1/2025', 22, 62, 'section_end', True)]

The second run changes only the exact Markdown heading prefix in memory. It is diagnostic, not a proposed literal replacement or persisted fix. No page text, decisions or application code were modified.

## Why downstream checks did not catch it

The consultation layer ingestion_units slices the saved start/end line range, verifies text digests and decision evidence, and excludes content outside that range. It does not independently know the true publication end. Validated text plus matching digests therefore preserves the wrong ownership range faithfully.

The initial full-edition harness checked self-consistency: expected pages were derived from the parser-produced locator, and fact count was compared with those same pages. It accepted49 rather than original44. This was an inadequate oracle, not proof of correct ownership. The later strict opening-end assertion detects the observed error but requires a new full replay after repair.

## Required invariants

1. Equivalent plain/OCR/layout heading representations identify the same boundary while locators continue to reference unchanged original text and line numbers.
2. Quality acceptance proves usable text, not publication ownership.
3. Every confirmed boundary identifies why it closes the act and the exact evidence/decision on which that conclusion depends.
4. More readable surrounding content cannot extend ownership without supporting boundary evidence.
5. Parent-to-annex linkage does not grant ownership of intervening text.
6. Uncertain boundaries remain unresolved and cannot publish facts or chat context as confirmed.
7. Source-specific names/heading expressions stay in configuration; production code contains no source, date, notice or page exceptions.

## R01 — Representation-aware boundary matching (30 minutes)

Own parser boundary matching and narrow unit tests. Inspect actual layout producer metadata before choosing normalization. Prefer a bounded structural matching view for genuine heading lines, retaining raw text/locators. Do not globally strip Markdown, normalize all body content, decode HTML, or rewrite approved candidates after validation. Consider whether heading, section-end and annex matching should share the same representation contract; change only supported cases.

Acceptance: plain versus Markdown ATX heading variants produce identical boundaries; original text/hash/line indexes are unchanged; inline hashes, code blocks, escaped hashes and ordinary body mentions do not become section boundaries; configuration still supplies identity expressions. Test plain/OCR/layout pairs and adversarial false boundaries. Stop if safe distinction requires producer metadata unavailable in retained candidates; document a separate metadata task instead of broad stripping.

## R02 — Explicit closing evidence and safe unresolved state (45 minutes, after R01)

Own ingestion_acts closure rules and the minimum evidence schema/validation needed. Inventory next_act, explicit_end, section_end, next_annex and edition_end before changing semantics. Preserve legitimate next-act/end-of-document closures, but represent their supporting locator/decision and closure type explicitly. Determine whether next_annex legitimately closes a continuous parent or only establishes a distinct annex; never use a link alone to absorb intervening sections. Cross-page boundary observations need an explicit dependency even if they are outside the owned text. Do not duplicate raw evidence into an unrelated unit or mark confirmed by identity alone.

Acceptance: valid continuous publications remain supported; unknown intervening sections do not become confirmed ownership; unrelated next annex cannot prove earlier content ownership; same-page units have disjoint line ranges; cross-page boundary evidence revocation invalidates confirmation; missing/unreadable boundary yields an explicit unresolved reason. All existing closure cases need regression review. Stop if this requires a schema migration exceeding the time box: specify its exact contract as a separate card.

## R03 — Boundary changes invalidate derived content (45 minutes, after R02)

Audit actual generation/update paths before implementing. Trace a changed selected extraction through reindexing, ownership evidence, grants, resource generations, facts and chat reads. Reuse existing fencing/reconciliation machinery. If those paths already correctly invalidate, add tests only. Do not create a second independent ownership store.

Acceptance: changing a selected boundary decision, removing evidence or revoking a source prevents stale facts/chat access; reindexing shrinks the locator and rebuilds only affected associations; retry/crash cannot expose a mixture of old and new ranges; repeat reconciliation is idempotent; legitimate annex linkage stays on the same workspace. Verify PostgreSQL transactions, not only pure parser output.

## R04 — Independent original-evidence release tests (30 minutes, after R01/R02)

Own test oracle, not parser logic. Use the private manifest and original captures as independent evidence. Expected boundaries must not be derived from the parser being tested. Retain the strict page oracle and add same-page forbidden text assertions and correct original line evidence. Parameterize small synthetic fixtures for serializer variants, batch splits, unrelated sections and annex linkage.

Acceptance: original opening22–62, annex67–69, exactly44 owned page-fact records; unrelated section text after the heading is excluded even on page62; original pre-edital audit excluded; native/layout/OCR/vision equivalent heading representations do not alter ownership; batches1/8 and a split before/after the heading yield identical results. The observed22–67/49 result must fail. Any approval flag alone must not satisfy the test.

## R05 — Full source replay and evidence receipt (45 minutes, after R01–R04)

Run from an isolated database/archive with the pinned official configuration, original digest and normal queues/APIs. Use validated cache first; native/layout/OCR before cached vision. Regenerate required positional proof through the worker; explicitly inspect page65 decision evidence rather than merely noting acceptance. Live Qwen only if deterministic extraction/proof cannot resolve an essential case and shared GPU availability permits. Keep unresolved pages visible and their reasons retained. Do not rerun OCR indefinitely; one full replay plus one bounded corrective replay per time box.

Acceptance: all69 pages have current accepted/rejected/missing outcomes recorded; the target has original22–62 and67–69 bounds, one workspace,44 owned fact pages and guarded consultation; no invented catalog rows; no skipped original-evidence checks; failure evidence retained. Verify the parser-fix regressions and integrated hash together. Unresolved unrelated pages may remain explicitly reported under V10's written acceptance, but cannot be counted as covered or silently used. Deployment remains later.

## Separate numeric-evidence work

Pages8/20 reject numeric_occurrence_missing;14/15/21 numeric_evidence_missing. These are not the cause of the22–67 expansion. Do not relax them as part of R01–R05. If needed, create a separate 30-minute diagnostic card comparing native, layout, OCR and original visible numeric spans; repair extraction or bounded positional proof with regressions. No source/page whitelist.

## Alternatives and implementation order

A literal regex exception for this heading is quick but leaves every other serializer-sensitive boundary exposed. Globally stripping Markdown risks false ownership at body/code lines and changed locator meaning. Replacing the whole crawler/model is unsupported by this reproduction. Recommended order R01→R02→R03→R04→R05, with R04 fixtures designed early but final original replay after all dependencies. Keep related tasks with the same implementer; no parallel edits to the ownership contract. Finish each card with tested output or an exact blocker; never promote a passing self-consistency check to an ownership proof.
