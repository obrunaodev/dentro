# V10 — Preflight blocked before full-edition replay

2026-11-10. Branch `codex/page-validation-v10`, based on V09 commit `d025ab1`. Worktree created at 18:58:22 -03. Investigation stopped at the plan's explicit missing-source-evidence gate, within 45 minutes. No implementation, deployment, GPU activity or protected-draft changes occurred.

## Result

**V10 is not complete.** Two separate gaps must be closed before the full source-to-catalog replay is meaningful. Prior V02–V09 unit/integration results remain useful, but they do not establish automatic normal-extraction adoption or official act ownership for this edition.

### 1. Normal extraction does not create authoritative validation requests

Verified production call sites:

- `backend/app/ingestion_extraction.py:_checkpoint` calls `ingestion_page_plan.retain_page_batch`, then calls `page_plan`.
- `backend/app/ingestion_page_plan.py:retain_page_batch` writes `document_page_versions` and physical metadata, without retaining immutable candidates or queuing validation.
- `backend/app/ingestion_page_cache.py:retain_native_batch` also writes only the legacy page cache and metadata.
- `backend/app/document_pipeline.py:_record_pages` writes legacy page payload/check pairs.
- `backend/app/ingestion_gazette_repair.py` writes CPU repair results through `retain_page_batch`, and vision results directly into `document_page_versions`.

Content searches for `retain_candidate`, `enqueue_validation`, and direct inserts into the immutable candidate/request tables show that the only current application producer outside their definitions is V09's explicit migration. The validator itself is executable, and the readers use selected decisions when a required policy exists, but ordinary newly extracted pages are not automatically handed to it by these writers.

Consequences:

1. A document with no required policy continues in the explicit legacy compatibility path.
2. A document already requiring current validation can wait for decisions that its extraction writer never enqueues.
3. Calling the legacy archive migration does not solve this: it preserves history without generating a decision or request for every cached page. The jobs migration replaces existing requests and eligible cached-verifier jobs; it is not a new-page ingestion bridge.

This is a producer-integration omission, not evidence that the numeric proof or immutable validator is broken. V09's bounded migration tests do not cover this missing automatic handoff.

### 2. The retained edition fixture has synthetic ownership evidence

The original PDF was verified against its retained SHA-256:

`69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`

Both available private databases were opened read-only:

- `/private/tmp/dentro-a03-assembled-result/progress.sqlite`
- `/private/tmp/dentro-a03-proof-replay/progress.sqlite`

Their edition context uses `publisher_fixture`, `https://publisher.example.org/journal`, fixture geography and JSON listing configuration. The act boundaries are literal fixture markers `BEGIN ...` and `END ...`; they are not a verified grammar for the original Diário. Neither database has the new immutable candidate table.

The proof-replay database has metadata for 69 pages and cached versions for all 69. Old checks accept 68 pages; page 65 is still rejected in that historical cache. There are 301 act rows. As the earlier assembled-replay receipt explicitly states, those rows are synthetic fixture artifacts, not 301 officially verified acts.

The original page-65 worker tests from earlier phases demonstrate that the new numerical comparison can accept the retained transcription through regenerated evidence. They do not rewrite these historical databases or automatically validate their other 68 pages. Therefore, the historical cache's rejection does not establish a regression in the newer page-65 validator.

Real TCE institution/organizer captures do exist in the repository. They prove bounded links/document lists and an official homologation document. The archived institution canary explicitly records `counts_as_covered=false` and `source_cutover_allowed=false`. Those artifacts do not supply the missing verified original-Diário listing-to-edition mapping and act/annex segmentation recipe. No assertion about the latest live bare-metal registry is made: this investigation inspected local code and retained evidence, not the live database.

## Missing evidence for the V10 gate

A replay manifest must contain or reference:

1. The verified official publisher registry entry and its authority evidence, with current reader revision.
2. The actual listing/index response connecting the edition date and exact original PDF URL to its SHA-verified archived bytes.
3. A reader/recipe shown to enumerate that listing, not a navigation-only or synthetic fixture result.
4. General act-boundary and issuer rules exercised against this real edition; page 22's opening edital must exclude the preceding unrelated audit.
5. Annex/continuation evidence showing which act owns the material on physical page 67.

A known official PDF URL or a correct OCR transcription alone cannot supply these ownership links. The original specification says to stop and split source-recipe verification into a separate task when this evidence is missing; that stop condition applies here.

## Small remediation work cards

These are proposed independent tasks, not completed changes or a rewrite of the protected architecture plan.

### V10-A1 — Connect public CPU extraction producers (45 minutes)

Own the public native/layout/OCR handoff and its tests. Use the existing immutable store, request queue, source fences and supervised validator. Compute runtime-policy/toolchain identity outside database locks. Retain candidate, queue request and checkpoint together. Preserve legacy compatibility only as an explicit transition mode. Do not create accepted selections in an extraction writer.

Acceptance:

- An actual extraction/checkpoint invocation creates the expected immutable candidate and exactly one current-policy validation job without test setup inserting those records.
- The planner waits for a current decision, then progresses after the real worker commits it.
- A crash before checkpoint leaves neither candidate handoff nor partial acknowledgement; rerun coalesces.
- Missing metadata/required native evidence produces a visible bounded dependency state, not an accepted Boolean or a repeating full-document extraction.
- PostgreSQL source/input changes and lease loss refuse stale completion; document/source lock order remains consistent.
- Private upload ownership and account references remain unchanged. No GPU call is required.

Stop and report if this cannot cover all CPU writers within the limit; name remaining writer call sites precisely. Keep related handoff work with the same implementer.

### V10-A2 — Connect vision and cached-repair producers (45 minutes; depends on A1)

Reuse A1's handoff for retained model text, normal vision completions and old cached rechecks. Do not let a Boolean or embedded independence claim select a page. Preserve explicit model retries and existing finite extraction budgets.

Acceptance:

- A cached legacy transcription reaches the trusted validator automatically through the production worker route, without manually inserting a request.
- The original page-65 response is accepted only after fresh positional/independent evidence is collected and committed.
- Wrong policy, modified bytes, expired lease and revoked source cannot select stale text.
- Existing accepted selections are reused; identical handoffs do not amplify jobs; a rejected page stays unresolved and can use the next permitted stage.
- No fresh GPU inference is required for these retained samples.

### V10-B — Verify the official Diário source recipe (45 minutes; independent of A1/A2)

Own only a new isolated evidence receipt/manifest and source-recipe tests; leave other drafts untouched. Start from official publisher/listing evidence, not the organizer's event page as a substitute for Diário ownership. Source-specific URLs and captured bytes belong in evidence/configuration, not parser conditionals.

Acceptance:

- SHA-checked original listing/edition captures and the verified authority/reader configuration form one reproducible manifest.
- Production parsing identifies the opening edital on physical page 22 without preceding audit text and attributes physical-page-67 annex material using official issuer/continuation evidence.
- Tests include an unrelated audit, an intervening act, repeated headers and an annex for another act, using general parser behavior.
- If current parsers cannot express the boundaries, report the exact missing general behavior with a bounded follow-up task; do not invent ownership assertions or mark the reader ready.

### V10-C — Run the complete vertical replay (45 minutes; depends on A2 and B)

Run the original 69-page edition through production ingress, validator, resolver, index, units, facts and projection. Do not insert expected catalog rows or accepted decisions in setup. Reuse retained text as candidates, never as trusted acceptance.

Acceptance: all 69 physical pages have exact-policy decisions or an explicit unresolved list; page 65 passes via the real worker; page 22 and annex ownership assertions pass with B's manifest; facts/catalog results come from the actual pipeline. Record the outcomes and stop on a real ownership gap. V11 remains closed until this gate passes.

## Verification performed

```text
python -m unittest test_ingestion_c09_tce_replay test_ingestion_tce_canary -q
Ran 5 tests in 2.083s

OK
```

These are the existing bounded captured-source tests; their success does not upgrade the missing Diário recipe to verified status. Database inspection was read-only. No full-edition current-policy replay was run or claimed. No application logic changed, so no new regression test is claimed.

Strongest alternative: import the old accepted flags and reuse the synthetic act recipe to obtain a green edition/catalog replay. Rejected because it would bypass the new trust boundary and conceal wrong publication/annex ownership.

Only this report was added. The protected main worktree retained the same dirty/untracked inventory.
