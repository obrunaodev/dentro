# C11: authorization-to-edital lifecycle

The allocation function existed but had no production caller. A CPU-owned opening
fixture reproduced the gap: after publication, `authorization_editions` still
contained zero rows. With the original projection module restored, the new test
fails at that exact assertion (`0 != 1`, 2.921 seconds).

## Implemented

- After its existing source, lease, identity, grant and generation checks, the
  projection now reconciles explicit authorization references from accepted owned
  PDF pages. It reads no more than eight contributing pages per association,
  requires the first physical page and a whole-document association, and uses
  the existing admission-pool/workspace lock order. It fetches no new files.
- Ministry-prefixed dated portarias and grouped Brazilian numbers use the
  existing strict number/date grammar. Unknown and multiple distinct references
  remain unresolved. Wrapped PDF lines are normalized for matching while the
  original passage and its text hash remain in the citation.
- Dashed agency-specific edital headings use the existing dated opening-header
  and operative-issuer checks when the simpler header parser cannot identify
  them. A different employing institution does not qualify.
- An existing authorization missing its reference gets one durable ordinary
  admission request from its current retained evidence. This preserves the
  existing workspace identity and aliases rather than updating identity keys
  directly. Repeated projections do not reset that request's retry budget.
- The existing explicit-full-allocation rule remains: a relationship alone does
  not exhaust an authorization. Full allocation dirties the authorization's
  projection; its subsequent projection/publication removes it from active
  output. Partial allocations keep their unknown IT-role labels.

This is backend reconciliation through existing workers and catalog API routes.
There is no new browser configuration screen, dependency, GPU work, or production
deployment.

## Verification

The frozen synthetic chain uses registry selection, listing/admission, actual
generated PDF bytes, CPU extraction, facts, projection, snapshot publication and
the authenticated catalog API. It covers:

1. Authorization visible with unknown IT roles.
2. Opening edital visible once, with its fully allocated authorization absent.
3. Deadline passage removes both from active API output.
4. An explicitly labelled reopening document restores the same edital identity.
5. Partial allocation retains the authorization after the known edition closes.
6. Previously null order references are re-admitted without duplicating the
   authorization workspace.

SQLite and PostgreSQL were tested in isolated CPU-limited containers with a
disposable database. The final focused run reported:

```text
Ran 38 tests in 19.820s

OK
```

An additional scoped-reopening regression reported:

```text
Ran 1 test in 0.000s

OK
```

The latter confirms that reopening one IT role does not reopen another role.
Adjacent lifecycle cases also cover whole and partial finalization and unknown
authorization labels. No live ALMG/TRF6 processing or nationwide recall is
certified by these synthetic cases. An earlier adjacent admission/event/lifecycle
run passed 78 tests in 77.562 seconds.

## Retained official CGU evidence

The existing `ingestion-v2-cgu-opening-canary.json` contains the official opening
text identifying edital 1/2026 and authorization by Portaria MGI 5.093, dated
22 June 2026. The parser regression uses that retained text and verifies both
identities, the citation relationship, and rejection of a different institution.

That text does not explicitly prove full allocation under the implemented rule.
It therefore must not be treated as proof that every remaining authorized scope
has been consumed. The official-text grammar test is distinct from the synthetic
end-to-end lifecycle chain; no new live CGU sweep was run here.

Hiding every authorization when any edital appears for the same institution was
rejected because a single authorization can cover several editions or scopes.
