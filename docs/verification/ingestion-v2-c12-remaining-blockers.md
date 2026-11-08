# C12 continuation: four CPU processing canaries

**Latest CEFET result:** [official evidence and exclusion replay](ingestion-v2-c12-cefet-754.md); earlier CEFET status below is historical.

**Latest ALMG result:** [owned-act replay passed](ingestion-v2-c12-almg-final.md); earlier ALMG blocker descriptions below are historical.

**Latest:** See [three-case replay](ingestion-v2-c12-three-case-replay.md): EMATER and TRF6 passed isolated processing; ALMG remains incomplete. Earlier status text is historical.

**TCE update:** The retained official homologation PDF now reaches `finalized` in the isolated replay. Earlier descriptions of the TCE failure below are historical. C12 remains incomplete.

**CGU update:** The isolated replay now reads the registration row on page 56 and reaches `registration_closed`. The description of the prior failure below is historical. TCE and other C12 cases remain unresolved.

**Update:** ANPD issuer-summary admission now passes the isolated CPU replay. The results below describe the earlier failed run; CGU and TCE remain unresolved. C12 remains incomplete.

Checked 8 November 2026 against the frozen decision time of 6 November 2026,
12:00 Brasília. C12 is **not complete**. The refreshed comparison is **failed**:
IFMG and Bacen are verified processing cases; ANPD is missing; CGU and TCE
reach preliminary/unknown rather than established exclusions. ALMG, TRF6 and
EMATER still lack complete successful replays; CEFET remains unresolved.

## Implemented and tested in this continuation

Added `tools/replay_c12_remaining.py` and retained four individual observations
under `docs/verification/c12-case-replays/`. The runner executes isolated user
selection, source routing, admission, owned PDF download where applicable,
CPU extraction, projection, snapshot publication and authenticated catalog reads.
It checks the expected lifecycle stage, not just absence from the active list.

Registry approval and listing transport are **synthetic test boundaries**. The
PDF bodies and authorization excerpts are retained official evidence. Listing
record titles and minimal edition descriptions are fixture scaffolding, not
newly discovered official listings. These tests establish processing behavior;
they do not prove live discovery, complete source coverage or production state.
No new runtime fix or deployment was made in this continuation. Earlier IFMG
fixes remain on this branch. No other drafts, GPU services or production database
were changed.

| Case | Actual result | Test output |
| --- | --- | --- |
| Bacen authorization | Active, authorized, IT roles unconfirmed | `Ran 1 test in 2.101s` / `OK` |
| ANPD issuer summary | Provisional edition, unknown, absent from active API | `Ran 1 test in 2.316s` / `FAILED (failures=1)` |
| CGU opening PDF | Preliminary/unknown, not established registration_closed | `Ran 1 test in 8.743s` / `FAILED (failures=1)` |
| TCE-MG homologation PDF | Preliminary/unknown, conflicting_official_events | `Ran 1 test in 4.077s` / `FAILED (failures=1)` |

All four ran on the bare metal in disposable containers: existing runtime image
`dentro-runtime:ingestion-v2-8683723`, stock runc, network disabled, 2 CPU cores,
2 GiB RAM, no GPU, isolated SQLite and 90–120 second process timeouts. Earlier
IFMG PostgreSQL verification is separate; these four were not PostgreSQL runs.
The CLI runner uses the existing test helpers with backend and backend/tests
on PYTHONPATH and writes observations to a writable `/out` mount. It exits 1
when an acceptance assertion fails, intentionally.

The gate changed from incomplete to failed because ANPD's previously minimal
historical observation was replaced with a reproduced failure. This is stronger
measurement, not evidence that this continuation broke production.

## A. Authorization summaries are misclassified

**Reproduction:** MGI's official inventory identifies Portaria MGI 5.092 of
22 June 2026 and says “Autoriza a realização de concurso público ... Agência
Nacional de Proteção de Dados.” Feeding that summary through admission produces
`workspace_kind=edition`, `identity_state=provisional`, no authorization reference
and an inactive unknown decision. Bacen's complete operative order passes.

**Boundary:** `backend/app/ingestion_admission.py` tests operative forms including
“fica autorizada”, “autorizo” and “autorizar”; the issuer's “Autoriza” summary
does not qualify and falls through to provisional edition admission.

**Proposed fix, one 45-minute work item:** support a typed authorization candidate
from a verified issuing-authority inventory with its exact act reference, target
institution and affirmative summary. Preserve the distinction between inventory
summary and retrieved operative body. Corroborate with official announcement
where required; do not classify arbitrary titles or third-party summaries as
legal authorization. Failed body access must not create an ordinary edital.
IT specialties, regime and workplaces remain unconfirmed when absent.

**Acceptance:** retained ANPD evidence yields one authorized opportunity with
IT roles explicitly unconfirmed and cited authority; repeated inventory records
for the same act do not duplicate it. Negative, proposed, conditional and future
authorizations do not become confirmed authorization. An unrelated ministry
order cannot change another institution's workspace. Bacen continues passing.

## B. CGU dates are readable but lost in a schedule table

**Reproduction:** the original PDF has 69 pages and about 225,377 native-text
characters. Page 56 contains “ANEXO I — CRONOGRAMA PREVISTO”, with columns
“Atividade” and “Datas previstas”. The registration row is 10/10 a 4/11/2026;
fee-exemption and other deadlines occupy neighboring rows. No registration
event was obtained from the native-page event probe. This is not an OCR failure.

**Boundary:** `backend/app/lifecycle.py::_registration_events` excludes fee,
exemption and appeal language. Flattened table text combines neighboring rows,
so exclusion language can suppress the real registration interval. The start
also inherits its year from the range end. The current semantic layout fallback
handles vacancy tables; readability alone does not request schedule layout.
The final decision also lacks original publication, IT-role, regime and workplace
facts; recovering dates alone must not be claimed to complete eligibility.

**Proposed fix, one 45-minute work item:** request bounded CPU layout only for
explicit schedule tables missing required events; parse activity/date cells
row by row, support unambiguous shared-year ranges and first/last-day hours,
and retain physical page/cell citations. Reuse the existing supervised fallback
and budgets. Do not add a CGU parser or send the whole PDF to a larger model.

**Acceptance:** the original page yields the correct registration range; adjacent
fee-exemption, payment, appeal and accommodation rows never supply registration
deadlines. Preserve genuine conflicting dates rather than silently choosing one.
Run the full PDF replay to establish registration_closed at the frozen clock;
if other missing facts still block that decision, retain and diagnose them.

## C. TCE homologation is recognized but not safely scoped

**Reproduction:** the official homologation PDF's page 1 explicitly names Edital
01/2025 and says “Homologar o resultado definitivo do Concurso Público de Provas
para Provimento de cargos de nível superior ...”. The decision retains both
summary and operative passages but returns conflicting_official_events/unknown.
Absence from the active list is therefore not a validated finalization.

**Boundary:** `backend/app/ingestion_events.py::_event_scope` treats generic
“cargos” wording as scope-limiting. `_whole_contest_homologation` recognizes a
narrow alternate formulation, not this act's formulation. The resulting scope
cannot establish the whole competition's finalization.

**Proposed fix, one 45-minute work item:** establish act-level scope from the
operative homologation, the governed edital identity and its generic description
of the competition. Distinguish that description from actual role/block limits.
Require owned evidence and exact edital linkage; identical institution names
alone are insufficient.

**Acceptance:** this TCE PDF becomes finalized/inactive with cited operative
scope. ALMG's role-specific 204/205 homologation must remain role-specific;
conditional/future homologation, another edital and partial blocks cannot close
the whole competition. Existing CEFET scope guards must continue passing.

## D. ANPD access fails independently of classification

The official issuing-ministry inventory was readable and lists both original
and republication DOU URLs. Direct requests returned HTTP 403, including a
request from the bare metal. One bounded anonymous browser attempt returned
HTTP 502 from the browser wrapper; that alone does not identify its underlying
upstream status. The receipt records these separately. No successful formal
DOU body capture is claimed.

**Proposed fix, one 45-minute work item:** retain upstream URL/status and failed
navigation dependencies in the private browser error response; classify access
denial separately from extraction failure. Coalesce retries per official URL,
apply finite backoff and use independently verified official issuer alternatives.
Keep unresolved operative-body acquisition visible and retryable. Never turn
an access failure into a permanent absence or an endless same-URL download loop.
Do not bypass publisher access controls.

**Acceptance:** deterministic denied-upstream and browser-failure fixtures
retain distinguishable causes; retries are bounded; the official inventory
candidate survives denial without becoming an edital. Successful later body
retrieval enriches the same act instead of creating another concurso.

## Remaining C12 acceptance work

Implement and regression-test A–C separately; D improves recovery/diagnostics
without replacing A. Replay ALMG, TRF6 and EMATER through their actual owned
acts and resolve CEFET's selection type from official evidence. Do not mark
unknown/inactive cases as correctly excluded. Run the frozen comparison again,
then perform the later release/production-copy validation phase before deployment.

The strongest alternative is mandatory model extraction for every document.
It was rejected: these failures concern admission grammar, row boundaries and
legal scope, and a larger model would not establish missing source authority or
fix access denial. Bounded deterministic parsing plus targeted CPU layout keeps
citations, resource limits and repeatable regression checks.

## Verification of the retained report

Local commands and output:

```text
python3 -m unittest discover -s backend/tests -p test_ingestion_coverage_comparison.py
Ran 12 tests in 0.040s
OK

python3 -m unittest discover -s backend/tests -p test_ingestion_c12_replay_evidence.py
Ran 3 tests in 0.003s
OK
```

`python3 -m py_compile tools/replay_c12_remaining.py` and `git diff --check`
completed with exit 0. The frozen comparison command exited 1 and wrote
`ingestion-v2-c12-result.json`, intentionally retaining the failing acceptance
status rather than treating passing report-consistency tests as a release pass.
