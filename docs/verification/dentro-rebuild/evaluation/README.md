# Offline comparison of the blind pilot week

This directory is for the evaluator. Never mount it, the answer-key directory, the
scored submission or the mapping receipt in a crawler. Input to acquisition is
the neutral A1 roots manifest and its official publication-date window.

The comparison uses two records created in order:

1. Acquisition writes the request log, evidence, candidates, day coverage and its
   own freeze manifest. The evaluator independently hashes this directory into
   `evaluation/seal.json` before reconciling individual publications.
2. The evaluator checks the inherited frozen files and maps saved observations to
   the A1 publication identities. Equivalent public locators need a separate
   `translations.json` entry bound to the original candidate line, URL and evidence
   hash. A translation changes scoring only. It cannot add a new observation.

Run from the repo root; this performs no network requests:

```sh
receipt=docs/verification/dentro-rebuild/evidence/c-blind-week
python3 -B -m rebuild.blind.acquire_week --verify "$receipt/acquisition"
python3 -B docs/verification/dentro-rebuild/evaluation/blind_week.py \
  "$receipt/acquisition" "$receipt/evaluation"
python3 -B -m unittest discover -s docs/verification/dentro-rebuild/evaluation
```

`daily.json` contains the 21 area/day comparisons. Its `found` and
`reviewed_found` arrays distinguish what the unchanged A1 scorer credits from
what the saved evidence confirms. Four separately documented entries in
`exceptions.json` do not modify the formal submission. `expected.json` lists
every labelled act, its candidate lines and exact URL overlaps with requests.
`mapping.json` accounts for each blind candidate, including unresolved and
unmapped observations. Fetching a shared edition does not identify an act in it.
`root_chains.json` checks that request parents lead to the same source's frozen
root; it does not prove that every child is an eligible concurso.

Each act counts once, on the primary in-window official publication date in the
frozen source record, or the earliest in-window official origin date when no
primary date is given. Candidate rows retain their individual dates. An empty
frozen denominator means no labelled act to score that day. Reading a publisher
calendar to its end does not prove coverage of other authorities in the region.

The submitted control-results array is empty: this run measures **publication
presence**, not eligibility or active catalog decisions. The full inherited
scorer consequently exits 1. Inspect its publication and decision fields
separately; do not label an unlisted acquisition a false positive or publish it
to a user's catalog solely because it appeared here.


## Separate post-blind discovery regressions

The notice and institution-directory handoff regressions run outside this frozen
comparison. They do not modify its acquisition, denominator, translations or
score. See the [EMATER notice report](../c-handoff-discovery.md) and the
[INB/UFMG institutional discovery report](../c-inb-ufmg-discovery.md).

To replay the independently qualified institution roots into a fresh output,
without network or database writes:

```sh
python3 -m rebuild.blind.handoff_directory_week \
  --policy rebuild/blind/handoff_directory_sources.json \
  --replay-capture rebuild/blind/fixtures/inb-ufmg-handoff \
  --output /private/tmp/dentro-inb-ufmg-regression-new \
  --start 2026-11-09 --end 2026-11-15
python3 -m unittest rebuild.blind.test_handoff_curl rebuild.blind.test_handoff_directory rebuild.blind.test_handoff rebuild.blind.test_handoff_week
```

The retained replay yields seven publication candidates, six with acquired PDFs
and one restricted listing only. It covers the six remaining INB/ICB regression
identities plus INB's separate second amendment. It remains bounded and is not a
new blind score, complete territorial fanout or a live production-readiness claim.


For explicitly selected live acquisition, the directory command supports
`--transport system-curl` without `--replay-capture`. This uses verified system
certificate trust with public-address pinning; default Python acquisition stays
separate. The retained report documents a successful local ICB-root request and
the default Python certificate-chain limitation.

## Timely public opening score

Use the offline opening scorer after freezing independent controls and capturing the measured public view. The unit is a distinct in-scope edital de abertura. Record the sampling frame, jurisdiction, period, candidate filters and how each original and effective application deadline were verified. A convenience sample estimates performance on those controls only. Keep the reference file and external listing articles outside acquisition.

```sh
python3 -m tools.score_opening_coverage --reference reference.json \
  --observations observations.json --as-of 2026-11-27T12:00:00-03:00
```

The scorer prints JSON with both input hashes. It reads two files locally. Capture producers and the independent reviewer establish provenance. The scorer checks identity and chronology and preserves links to their evidence.

| Input | Required fields and meaning |
| --- | --- |
| Reference object | `method` records sampling and verification. `openings` contains eligible, officially verified controls. Record unverified leads and exclusions in the accompanying sample ledger. |
| Opening identity | `scope`, `issuer`, `edital`, `original_url`, `published_on` (original official date as YYYY-MM-DD). The same five fields appear on each matched trace or public row. A shared edition can contain several separate editais. |
| Opening control | Identity, unique `id`, `verification` (retained official evidence for the opening and deadline), `deadline` (offset-aware timestamp, local date, or null for unknown). Optional `timezone` gives the official IANA timezone. Supply it for date-only deadlines, historical absence, and same-publication-day measurements. Optional `publisher` is the exact registered route URL. |
| Verified aliases | An optional opening `aliases` array. Each row supplies `verification` and differing `issuer`, `edital` or `original_url` values. Supply evidence identifying the same act at both locators. Every other identity field must match. |
| Observations object | `blind_run` cites the independent acquisition and its neutral inputs, or records the absence of retained run evidence. `stages` and `public` are arrays. Empty arrays preserve the evidence gap. |
| Trace | Opening identity, `stage`, `status` (passed or failed), `observed_at` with offset, and `evidence`. Stage order is route, date, original, qualification, linkage, signed_delivery, public_visibility. Scoped failures before an act was known can use the route checks below. |
| Public appearance | Opening identity, `contest_id`, `lane` (confirmed or to_confirm), `observed_at`, `evidence` for actual candidate visibility and `signed_receipt` for the same revision. Untimed appearances use null and earn no timing credit. A signed receiver timestamp alone measures delivery. A browser capture or audited public response measures visibility. |
| Acquisition lineage | A passed signed_delivery trace can include `mode` (unattended, manual, or replay), `lineage_evidence`, `contest_id`, and `signed_receipt`. Unattended evidence must trace the scheduled neutral roots/date job through the original to that exact published revision. The public appearance must follow that delivery and precede the application cutoff for timely unattended credit. |
| Optional `route_checks` | `scope`, `publisher`, inclusive local dates `from` and `through`, `stage` (route or date), `status`, `observed_at`, `evidence`. A failed publisher check must match the control's verified publisher exactly. A check across all configured roots uses publisher `all_configured_roots` and supplies `completeness_evidence` for that exact scope and period. |
| Optional `history` | `scope`, offset-aware `from` and `through`, `evidence`. Include a row only when the underlying evidence exhausts public appearances, revisions, lane changes and withdrawals for the measured candidate view throughout the interval. Positive observations for that history must be in `public`. A single current listing or daily sample cannot attest to continuous history. |

The elapsed-deadline denominator includes every verified control with a known cutoff already passed at the audit time, including unresolved visibility. Its confirmed unattended numerator counts openings with positive public and acquisition evidence. The two lane counters can overlap after promotion from **A confirmar**. The mutually exclusive outcomes count each opening once, preferring timely confirmation. The report retains controls with pending or unknown deadlines. Future publication dates are excluded using the supplied opening timezone, or the audit timestamp's offset when no zone is supplied.

At the exact deadline the opening is already late. For a date-only cutoff, an appearance before the local closing day is provably timely. An appearance during that day has uncertain timing. Proven late appearances and proven misses require a complete history from the original local publication day through the cutoff. A present-day snapshot taken after applications closed proves only that the opening was visible by the snapshot time. An empty `timely_confirmed_modes` list means that the acquisition path for timely confirmation is unverified. A stage diagnosis of `unknown` preserves a missing trace. The reported failure is the earliest evidenced stage still unresolved as of the audit, after accounting for later successful stages. The separate blind-run failure preserves an unresolved crawler gap when a human recovers the opening. An unlocated public appearance prevents a definitive finding of absence. A duplicate requires distinct public contest IDs for one exact opening at the same observation instant. A single contest ID associated with distinct opening identities without a verified alias is ambiguous and earns no credit.

## Public-view recall check

`tools/opening_recall.py` answers a narrower question that can be run from any machine with the preview tunnel: of the verified openings in a reference file whose deadline has not passed, how many can a candidate see in the public catalog now? It reads every current and historical catalog page and `cobertura.json`, then attributes each miss to the coverage-map status of its scope (`route`, `route_not_enrolled`, `route_not_checked`, or `after_route_check`). A miss after a checked route still needs iaia traces to tell date, original, qualification and delivery apart. It matches by exact original URL, or by municipality name plus normalized edital number, and does not cross-check signed receiver revisions; use the scorer above for that.

```sh
python3 -B -m tools.opening_recall --reference reference.json --base http://localhost:18129
```

First run, 2026-11-27, on the five SP DiOE controls: 1 of 5 open openings visible (Adolfo); three missed after a checked route (Birigui, Urânia, Catiguá) and one with no verified route (Bofete). [Receipt](../evidence/sp-opening-recall-20261127.json)

### National reference set, 2026-11-27

The frame is every listing on PCI's five regional pages and its national section at capture time (520 rows). The sample takes, per UF, the PCI rows whose headline mentions concurso and not seletivo, estágio, residência or credenciamento, ordered by sha256 of the PCI URL; the first four per UF are used, and the sample was frozen before verification. Roraima had no PCI listing. Six independent verifiers traced the 73 leads to the edital in a Diário Oficial, órgão site or banca event page, downloaded and hashed it, and confirmed issuer, permanent posts and dates from the document. PCI text was not used as evidence. [Frame, sample, brief and per-batch rows](../evidence/national-opening-controls-20261127/) · [Reference](../evidence/national-opening-controls-20261127.json)

Of 73 leads, 65 are verified eligible openings. 2 were excluded as temporary contracts, 3 could not be reached (AC-1, BR-1, PR-2), and 3 lack a deadline or publication date (RJ-1, PI-4, RJ-3). Two reviewer decisions are recorded in their rows: ES-3 (cadastro de reserva for permanent posts) is eligible, and GO-1 cites the municipality's transparency record because no edital PDF is published. PCI's closing date disagreed with the official document for at least 15 leads, as the verifiers reported.

Recall at 2026-11-27T18:54Z: **0 of 57** openings still accepting applications were visible in the public catalog (39 municipal, 10 state, 8 federal). A name-only cross-check against all 80 catalog entries found no missed match. Misses by coverage-map stage: 30 with no verified route, 11 with a route not yet checked, 16 after a checked route. Verifiers found 48 of the 57 editais on banca pages, 7 on órgão sites and 2 in a Diário edition they could open; this reflects where the document was easiest to reach, not that the Diário lacked it. [Receipt](../evidence/national-opening-recall-20261127.json)
