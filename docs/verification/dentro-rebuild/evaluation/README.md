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
python3 -B rebuild/blind/acquire_week.py --verify "$receipt/acquisition"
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
