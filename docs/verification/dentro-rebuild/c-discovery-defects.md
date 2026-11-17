# Phase C · Three discovery defects repaired

**Implemented and verified in isolation on 2026-11-17.** One Sol 6.1 Ultra worker implemented the repairs; the parent independently reran the counterexamples, relevant tests and official captures. The changes cover event authority, missing-date reporting and provider identity. PostgreSQL integration, deployment and the broader Phase C acceptance gate are unchanged.

## Before and after

The independent probes reproduced each defect against baseline commit `3610472` before checking the repaired reader. Fetching was replaced only at the HTTP boundary; identity, policy, parsing and discovery functions ran normally. All URLs and documents in these probes are synthetic.

| Case | Baseline | Repaired outcome |
|---|---|---|
| Selected banca `/events/view?event=7` links to a dated generic `Resultados` entry with `event=8` | Other event requested; one PDF acquired under the original notice; no gap | Competing event not requested or acquired; explicit authority gap retained |
| Approved event lists a dated PDF and an undated attachment on its approved file host | Dated PDF acquired; undated link omitted; `complete_supported_graph` and no gaps | Dated PDF acquired; undated edge and missing-date gap retained; undated PDF unrequested; `incomplete` |
| Two qualified CMS instances at `/school-a/` and `/school-b/` on the same host reuse Docman ID 100 and the same date | One document acquired; second file skipped; no gap | Two distinct publications and both PDFs acquired |

[Baseline probe results](evidence/c-discovery-defects/independent-probes-before.json) · [Repaired probe results](evidence/c-discovery-defects/independent-probes-after.json)

## Engineering decisions

**Event authority is distinct from source permission.** A scope-approved host may publish many concursos. Selected event endpoints retain their learned query values; another event cannot inherit their authority through a generic caption, a pagination link or an approved redirect. Query keys and values come from the selected source URL, without concurso-specific branches or a fixed list of parameter names.

The initial official delegation may legitimately use a banca's opaque identifier unrelated to the public edital number. After selection, that banca resource's own identity is bound. Fetched HTML document intermediaries also retain their resource binding before their contents are expanded. PDFs and pagination are handled separately. The tests preserve valid `view?id=7` → `download?id=123` links, additional document query fields, multi-file intermediaries and permitted redirect aliases.

The strongest alternative considered was full query equality across every endpoint. It was rejected because an event's identifier and a download's file identifier can use the same parameter name with different meanings. The repair checks the relevant selected endpoint and requires source/document evidence for other transitions.

**Missing dates remain evidence gaps.** An identifiable undated ordinary or restricted attachment is retained as an edge with an explicit missing-date reason, without a request or an invented publication date. This includes same-institution PDFs and download endpoints whose captions explicitly name the matching edital. Adjacent row dates and the page's date do not fill the missing value. The outcome is an incomplete graph rather than a successful negative.

**Provider identity includes its qualified namespace.** Recognized Docman IDs now include the most-specific canonical source-scope URL, protocol, provider ID and official date. Separate CMS instances under one host cannot collide. Genuine aliases inside one qualified namespace retain their listing origins and merge; matching titles alone never merge. Renaming a configuration's source ID does not change the derived publication identity. Ambiguous equal source scopes, including equivalent trailing-slash declarations, fail before acquisition.

The additive `provider_namespace` evidence field identifies that scope. Provider-derived candidate IDs consequently change from the earlier host-only calculation. No database, private reference, historical verification receipt or live catalog was rewritten.

## Verification

From the repository root:

```sh
python3 -B -m unittest discover -s rebuild/blind -q
python3 -B -m unittest discover -s docs/verification/dentro-rebuild/evaluation -q
python3 -B -m unittest discover -s docs/verification/dentro-rebuild/answer-key -q
```

Independent output:

```text
Ran 57 tests in 5.472s

OK
Ran 13 tests in 0.004s

OK
Ran 13 tests in 0.035s

OK
```

The **83 passing tests** include the exact counterexamples and additional cases for arbitrary event query names, duplicate/conflicting values, generic sibling links, institution-to-organizer delegation, HTML intermediaries, conflicting redirects, valid downloads, pagination, ordinary/restricted missing dates, separate CMS paths/hosts/protocols, genuine aliases and policy ambiguity.

Independent official-capture replays preserved the prior results:

- **EMATER:** 1 retained notice → 3 dated attachment candidates. One PDF acquired and two explicitly bounded transfers. The original 1,946 candidate rows survive unchanged in the new 1,949-row output.
- **INB/UFMG:** 2 qualified institutional roots → 7 unique publication candidates. Six PDFs acquired and one restricted response represented by public-listing evidence. Genuine ICB navigation aliases still merge.

These replays use the commands and captured HTTP evidence from [the EMATER verification](c-handoff-discovery.md) and [the INB/UFMG verification](c-inb-ufmg-discovery.md). They do not revise the original blind acquisition or its score.

## Limits and handoff

The reader remains conservative where an event transition cannot be proven. Undated document-action links remain visible gaps; the repair does not fetch them speculatively to find a date later. A transport may receive a scope-approved redirect body before the reader checks event identity, but conflicting content is not expanded or marked as acquired publication evidence.

These results apply to the isolated reader/CLI. No new browser interface or deployment is included. No packages were added. The original sealed evidence, unrelated drafts, running services and shared GPU workloads were preserved.

**The three audited defects are closed by this regression exercise; Phase C remains open.** The separate remaining gate is the integrated C3/C4 path: durable observations and pending work, interruption/resumption, unchanged overlap, backdated additions and stale/revoked-route refusal, followed by bounded source-period qualification and independent acceptance. This task does not implement that integration.
