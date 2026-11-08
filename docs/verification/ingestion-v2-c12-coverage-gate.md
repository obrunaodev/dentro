# C12: independent expected results and a failing IFMG acceptance check

**Latest outside-entry assessment:** [Receita and CGU evidence](ingestion-v2-c12-outside-assessment.md). The expanded comparison fails on the historical active CGU authorization.

**Latest CEFET result:** [official evidence and exclusion replay](ingestion-v2-c12-cefet-754.md); earlier CEFET status below is historical.

**Latest ALMG result:** [owned-act replay passed](ingestion-v2-c12-almg-final.md); earlier ALMG blocker descriptions below are historical.

**Latest:** See [three-case replay](ingestion-v2-c12-three-case-replay.md): EMATER and TRF6 passed isolated processing; ALMG remains incomplete. Earlier status text is historical.

**TCE update:** The retained official homologation PDF now reaches `finalized` in the isolated replay. Earlier descriptions of the TCE failure below are historical. C12 remains incomplete.

**CGU update:** The isolated replay now reads the registration row on page 56 and reaches `registration_closed`. The description of the prior failure below is historical. TCE and other C12 cases remain unresolved.

**Update:** ANPD issuer-summary admission now passes the isolated CPU replay. The results below describe the earlier failed run; CGU and TCE remain unresolved. C12 remains incomplete.

Current continuation: see [remaining blockers](ingestion-v2-c12-remaining-blockers.md).
The refreshed frozen gate fails: IFMG and Bacen pass processing validation;
ANPD admission, CGU schedule extraction and TCE homologation scope remain blocked.
The sections below retain the initial historical run, not the current result.

Historical baseline at cce3669: the comparison tooling and nine-case evidence manifest were implemented.
The IFMG processing failure below is now resolved by the semantic-layout continuation;
see ingestion-v2-c12-semantic-layout.md for the current result.

Status of that initial run: the comparison tooling and nine-case evidence manifest are implemented.
C12 acceptance is **not complete**. The original IFMG PDF still does not produce
an active catalog entry, and the other audited cases have not all been replayed
through their complete production-equivalent chains. No deployment was performed.

## What the comparison proves

The expectation file freezes the decision date at 6 November 2026, 12:00 Brasília
time. It contains nine audited cases, source URLs, retained-artifact checksums,
available original-content checksums and missing metadata. Expectations are
separate from observed catalog results.

The comparator reports missing expected opportunities, unexpected active cases,
required-label mismatches, unresolved cases and cases without full workflow
verification. An item absent from the catalog does not automatically count as a
correct exclusion. The nine cases are a sample, so additional active items are
reported as outside the benchmark scope rather than automatically called errors.
CEFET 754/2026 remains unresolved and contributes neither a success nor a definite
failure. TCE 1/2025 is classified as excluded using its retained official
homologation order, verified by the existing C09 PDF replay.

The checked-in result is a **historical audit plus an isolated IFMG replay**,
not a fresh live catalog measurement. Bacen/ANPD label mismatches mean that the
earlier minimal API capture omitted the required role-status field; they do not
prove today's live labels are wrong. The older CGU authorization is not silently
equated with its closed edital: its remaining allocation is a separate unresolved
question.

## Official evidence added

- The complete IFMG 1077/2026 PDF was fetched from its stable official download
  URL. All 1,290,671 bytes match the earlier audit checksum
  `4d731798abbe4dcbc25520921a3487f4bf41f33780225ac43ec3e108e77876ef`.
  Its computing vacancy rows are on page 9; the registration paragraph is on
  page 2, with a 13 November 2026, 18:00 closing time.
- The official ANPD article was captured. Its published/modified metadata is
  dated 24 June 2026 and it explicitly cites Portaria MGI 5.092/2026. This is
  authorization evidence, not confirmation of IT specialties.
- ALMG's 4 June 2024 gazette was read with Poppler. Only the operative page-6
  homologation paragraph and source checksum are retained in the new receipt;
  unrelated appointment names are omitted. It explicitly covers computing
  specialties 204 and 205 under Edital 1/2022.

No third-party concurso aggregator supplies an expected disposition.

## IFMG workflow result

`tools/replay_c12_ifmg.py` runs the existing isolated account/selection, registry,
listing, admission, owned download, CPU extraction, page-fact, projection and
authenticated catalog machinery. Publisher listing/registry boundaries are
synthetic fixtures; the complete PDF is the original official file. This probe
therefore does not certify actual IFMG discovery. The separate C08 portal replay
continues to test retained real directory, DOU and portal evidence.

The probe made no direct catalog insertion and used no agent or GPU. It processed
116 accepted physical pages. The catalog API returned no active IFMG item.

Two demonstrated processing blockers are retained in
`ingestion-v2-c12-ifmg-replay.json`:

1. The native vacancy table yielded no IT role facts, despite computing
   specialties being explicitly present in its first column on page 9.
2. Event extraction yielded an unresolved 13 October–13 November registration
   interval plus a conflicting global deadline of 13 October at 18:00. The
   resulting decision is preliminary with `conflicting_official_events`.

The last successfully established case stage is document extraction; CPU facts
and the API were executed, but did not establish an eligible active opportunity.
This is a processing failure, not a missing download.

The final bounded acceptance run reported:

```text
Ran 1 test in 14.603s

FAILED (failures=1)
```

The failed assertion is `0 != 1 : IFMG must reach the active authenticated API`.
The probe exits nonzero so this cannot silently pass release validation.

## Tool verification and reproduction

Final comparison/evidence unit verification:

```text
Ran 11 tests in 0.039s

OK
```

A separate isolated comparison plus original TCE homologation and IFMG
directory-to-portal replay reported 12 tests in 7.575 seconds, all passing.

From the repository root, this verified comparison command currently exits 1:

```sh
python3 tools/compare_ingestion_coverage.py \
  docs/verification/ingestion-v2-c12-expected.json \
  docs/verification/ingestion-v2-c12-observed.json
```

Exit codes are 0 for passed, 1 for failed and 2 for incomplete. Different frozen
clocks are rejected. A future live canary must refresh expectations for its
actual date; this historical result must not be relabelled as live coverage.

The IFMG acceptance probe was executed in the existing isolated runtime with
`PYTHONPATH=/task/backend:/task/backend/tests`, 2 CPU cores, 2 GiB RAM, no network
and a 120-second process timeout. Its command was
`python tools/replay_c12_ifmg.py`. The retained report uses
`/tmp/c12-ifmg-stage.json` inside that disposable runtime.

## Work required before C12 can close

1. Add a regression from the real registration paragraph and remove the
   contradictory deadline without discarding legitimate date conflicts.
2. Provide bounded table/layout fallback when readable native text yields no
   role facts; preserve row/column ownership and avoid treating qualification
   text as a role. Do not add an IFMG-specific parser or inject catalog rows.
3. Rerun the IFMG acceptance chain and capture full, correctly labelled API
   observations for the other resolved cases. Keep CEFET unresolved until
   sufficient official evidence establishes its selection type and eligibility.

These runtime fixes were not included in this comparison-focused change. A
manually inserted active row was rejected because it would hide the demonstrated
ingestion failure rather than validate the workflow.
