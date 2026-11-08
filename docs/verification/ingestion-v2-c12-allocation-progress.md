# C12 authorization allocation: evidence pipeline, not yet a catalog fix

## Status

Continuation: explicit allocation updates are now reversible when the same
edition's retained proof changes from full to partial. The authorization flag
and its projection request change in the same existing fenced transaction.
Other explicitly complete linked editions still keep the authorization allocated.
This does not yet invalidate removed links, revoked sources or numeric allocation
decisions, and it does not complete the automatic evidence-change workflow.
The focused reversal regression passed: `Ran 1 test in 1.333s`, `OK`.

The CGU allocation defect is **not fixed**. The existing full catalog replay
still reports an active authorization. The last replay in this worktree ended:

```text
Ran 1 test in 9.061s
FAILED (failures=1)
```

The replay uses the official ministry index summary and original organizer
PDF with synthetic registry and listing transport. Its authorization summary
does not itself contain the authorized vacancy count. The separate official
agency page has not yet been joined into that replay's catalog decision. The
failure is retained; the historical comparison has not been changed.

## Implemented and verified in isolation

1. On an accepted owned PDF, a bounded CPU layout request recognizes a
   supported immediate-vacancy table with a grouped header split across two
   physical pages. It cites the original document, both pages and the exact
   count cells. Approval-limit columns, unresolved continuations, conflicting
   totals, overlaps and incomplete rows are not counted. The mechanism uses
   document structure and words, not institution names or fixed quantities.
2. In a separate synthetic-transport replay, the original CGU PDF progressed
   through native extraction, CPU Docling, fact retention and authorization
   projection. Its nine immediate-vacancy rows totaled 60, and the cited
   table was attached to the authorization/edital relationship. The
   relationship deliberately remains `allocation_complete=false`.
   When the authorization's own current record states a role and quantity,
   the relationship now also records a diagnostic comparison against one
   opening table. Equal, partial and conflicting totals are distinguished;
   different or ambiguous role scopes remain unresolved. This comparison
   does not change catalog status or establish that the sources are current.
   Edition projection can additionally attach a claim from a separate current
   institution source when its organization and order reference match. The
   claim is checked again in the edition projection transaction. A newly
   observed claim does not yet automatically dirty an already-projected edition;
   the link is a diagnostic snapshot and must not be used as a final decision.
   An isolated worker replay now processes the archived CGU agency HTML and
   original PDF together and records an equal 60/60 comparison on the matching
   relationship. Its registry, listing and authorization workspace are test
   fixtures, and it deliberately does not assert a final catalog decision.
3. Institution inspection now retains and indexes explicitly stated
   authorization quantities by verified organization and order reference.
   It works for ordinary and hierarchy-based institution pages, including a
   hierarchy page without an opening PDF. Lookups check the current record,
   reader, publisher authority, original archive digest and observation time.
   The lookup is a **snapshot**; a caller must recheck its dependencies in the
   transaction that changes catalog state. A transaction guard for an individual
   claim is implemented and tested on SQLite and PostgreSQL, but catalog
   reconciliation does not call it yet.
   A bounded archive-only backfill now queues CPU work for selected, already
   inspected institution pages whose claim results are missing or use an older
   claim parser policy. It preserves the inspection state, validates the current
   source and original archive, and does not fetch the page again. Oversized
   section context and unreadable archives remain unresolved. Claim parser
   policy 2 preserves explicit specialty qualifiers and rejects an ambiguous
   comma-separated specialty rather than silently widening the authorized role.
4. The actual archived CGU institution page was replayed through the scoped
   CPU inspection path with synthetic listing transport. The resulting claim
   identified order 5093/2026 and 60 positions. Tests also used a different
   order, quantity and role. This does not prove the source was observed before
   the historical comparison clock.

The evidence is stored in `ingestion_page_facts`, `authorization_editions`,
`ingestion_inspection_evidence` and the new `authorization_quantity_claims`
table. It is backend-only: no browser control or catalog decision consumes the
new quantity claim yet. New fact parsing uses parser revision 24; deployment
would schedule existing accepted pages for bounded fact refresh.

## Work required before calling the defect fixed

1. Reconcile current institution claims with current owned opening-table
   evidence only for the same verified organization, exact order reference,
   confirmed edition, role scope and applicable publication dates. Do not sum
   partial editions unless their scopes and non-overlap are proved. Missing,
   conflicting, conditional or unsupported evidence must remain unresolved.
   Verify that discovery actually reaches the relevant agency pages for the
   selected locations, and validate the backfill against a production copy.
2. Before changing a catalog decision, pin and recheck every claim, reader,
   source, archived digest, owned resource generation, extraction policy,
   predecessor-page token and edition identity in the publication transaction.
   If any input changes, discard the candidate and recompute it. Wire source
   changes, revocation, amendments and retraction to schedule recomputation.
3. Replace the existing permanent `allocation_complete` behavior with a
   derived, reversible decision, including the old explicit-exhaustion path.
   A later revision or revocation must be able to restore an authorization.
4. Add end-to-end tests for complete and partial allocations, multiple editions,
   repeated runs, source changes during commit, revocations and historical
   clocks. Extend the CGU replay to ingest both independent official sources
   with honest provenance; run it before changing the comparison result.
5. Validate the migration and replay on a production copy before deployment.
   No live catalog, service, GPU or production database was changed in this
   task. The new database table and code exist only in the isolated worktree.

Automatically hiding every authorization for an institution once any edital
appears was rejected because an authorization may cover other roles or later
editions. A numerical match alone is also insufficient when its sources can
change or its role scopes do not match.

## Test receipts

```text
Full owned-PDF evidence replay:
Ran 1 test in 28.887s
OK

Focused final regression run:
Ran 63 tests in 75.597s
OK

Quantity comparison and owned-link tests:
Ran 6 tests in 1.268s
OK

Agency-page and original-PDF worker replay:
Ran 1 test in 32.798s
OK

Archive-only claim backfill, SQLite:
Ran 10 tests in 16.642s
OK

Archive-only claim backfill, isolated PostgreSQL:
Ran 10 tests in 25.837s
OK

Earlier broad isolated regression run:
Ran 183 tests in 223.450s
OK (skipped=86)

Selected PostgreSQL integration tests:
Ran 4 tests in 9.343s
OK

Historical claim timing and PostgreSQL source revalidation:
Ran 1 test in 1.878s
OK
```

All processing tests used isolated containers with CPU limits and no network;
the source PDF and official pages were previously captured fixtures.
