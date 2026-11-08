# C12: two catalog entries outside the original sample

The assessment uses the frozen comparison time, **6 November 2026 at 12:00 in
Brasília**. The historical public catalog was captured at 12:59 that day; it is
not a measurement of today's deployment. The independent comparison now includes
both entries, so there are no longer any unassessed entries outside its sample.
Its result is **failed** because the historical CGU authorization is active.

## Receita Federal — valid authorization, IT unconfirmed

The issuing ministry's order index identifies Portaria/MGI 5.505/2026 and the
institution. Ministry and Receita sources identify 146 authorized positions:
116 Analista-Tributário and 30 Auditor-Fiscal. The available official material
reviewed does not establish a specific IT specialty. The Receita updates page
was last modified on 22 October 2026 and describes organizer procurement; it
does not establish a published opening edital. Under the user's rule, an
active authorization with **IT roles unconfirmed** is appropriate on the
reviewed evidence. This is not proof that no later edital exists anywhere.

The original public snapshot showed the authorization but did not retain its
IT-confirmation label. A separate isolated replay of the actual ministry index
title and summary produced `authorized`, `role_status=unconfirmed`, and the
correct order reference. It used a synthetic approved registry and listing, not
a live discovery run. Output: `Ran 1 test in 2.662s`, `OK`.

General fix: order-reference parsing now handles a slash between the word
Portaria and the issuer abbreviation. Previously `PORTARIA/MGI` did not yield
an order reference, breaking both numbered authorization admission and its
future relationship to an edital. The fix does not name any institution.

## CGU — historical active authorization is incorrect

The official CGU page identifies Portaria MGI 5.093/2026 as authorizing **60**
vacancies. The official opening edital explicitly cites that authorization.
Its structured table has nine rows of immediate vacancies: 20 + five rows of 2
+ three rows of 10 = **60**. Its separate final `TOTAL` column describes the
limit of candidates approved, not immediate vacancies, and must not be summed as
vacancies. The CGU's dated 9 October announcement independently says the opening
has 60 vacancies, including 30 IT vacancies. Its official concurso page states
registrations ended on 4 November. These sources support treating the old
standalone authorization as consumed by this closed opening, not a separate
future opportunity, at the comparison clock.

An isolated replay admitted the official MGI index summary as the authorization,
processed the original organizer PDF, linked the exact order reference, and
projected both records. The opening became `registration_closed`, but the
standalone authorization remained active with IT unconfirmed. The canary exited
nonzero as intended:

```text
Ran 1 test in 10.076s
FAILED (failures=1)
```

The saved diagnostic is `c12-case-replays/cgu-allocation.json`. Its inputs use
synthetic registry and listing transport and an original hash-verified PDF;
it is not a production write. It reproduces the general behavior independently
of the legacy snapshot. **The CGU automatic-allocation bug remains unfixed.**
The current implementation records an explicit order-to-edital relationship but
sets `allocation_complete` only when an edital literally says it exhausts the
authorization. Neither a bare reference nor a closed registration proves that
all vacancies were used: an authorization can support multiple editions.

A safe implementation should be broken into bounded work:

1. Extract the order's authorized positions and total from current, verified
   official evidence with exact source, revision and passage citations. Do not
   invent numbers from an order title or treat a second institution's order as
   the same authorization.
2. Extract the opening's **immediate-vacancy** totals from cited table cells,
   retaining header hierarchy, row completeness and physical-page ownership.
   This real table spans PDF pages 2–3, and the approved-candidate limits use a
   second total column. Repeated headers, reservations, merged cells and page
   continuations must not double-count. Unknown or contradictory tables stay
   unresolved.
3. Link those facts only when institution, explicit authorization reference,
   opening identity, role scope and dates agree. Mark the authorization fully
   allocated only when the complete eligible allocation accounts for the order;
   partial or missing quantities remain visible as unconfirmed.
4. Make the conclusion derived from current evidence: revised, retracted or
   revoked evidence must re-evaluate the authorization, rather than leaving a
   permanent stale allocation flag. Include repeated-run, partial-allocation,
   multi-edital, revocation and historical-clock regression tests.
5. Rerun the real official CGU canary until the authorization leaves the active
   catalog, then rerun the comparison. Validate production-copy migration and
   publication separately before deployment.

The alternative of suppressing an authorization whenever the same institution
publishes any edital was rejected: it would hide legitimate remaining authorized
positions and other editions. No hand-created catalog correction was made.

## Verification and boundaries

Official source bodies, including the ministry inventory, agency pages and
organizer opening, are retained as gzip fixtures with SHA-256 checks in the
expanded comparison manifest. The comparison now has eleven independently
assessed cases: ten processing observations match and the historical CGU entry
is `unexpected_active`. The receipt for Receita is from an isolated replay;
the CGU failing observation is the original public capture. No current live
catalog or deployment was checked.

```text
Authorization, allocation and admission regression suite:
Ran 39 tests in 51.979s
OK

Official outside-entry evidence tests:
Ran 3 tests in 0.058s
OK

Frozen comparison tests:
Ran 13 tests in 0.051s
OK

Replay evidence tests:
Ran 3 tests in 0.013s
OK
```

No GPU, production database, running service or other draft was changed.
