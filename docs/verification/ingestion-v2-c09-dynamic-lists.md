# C09: newly populated organizer document lists

The heading-bound C09 organizer reader now checks each current captured event for
additional nonempty top-level document lists. It infers each list's fields from
the event response and requires a unique matching filename, title and displayed
date in the rendered page. The inferred pointers are stored in that event
record's `listing_evidence.auxiliary_proof.discovered_publication_lists`; the
source registry and reader revision are not rewritten. Replaying the record
rederives the mappings from the archived evidence. Older receipts without that
field replay with their original interpretation.

The existing bounds remain: four configured and discovered lists combined,
64 rows per list, and 128 total documents. A candidate document list without
unambiguous rendered evidence fails collection instead of granting its links.
Initial reader discovery also supports an event whose top-level lists are all
empty: it retains the verified route and displayed title with
`pending_publication_schema=true` and null document pointers/fields. No file
permission is inferred from an empty list. Later captures discover populated
lists using the same rendered evidence requirements. Nonempty unqualified lists
still prevent initial automatic configuration. Arbitrary nested lists and other
organizer protocols remain outside this contract.

In an isolated CPU-only container with disposable SQLite and PostgreSQL test
databases, the focused and adjacent organizer suites reported:

```text
Ran 69 tests in 101.310s

OK
```

The tests include an empty list becoming populated with differently named
fields, repeat refreshes, removed-link permission fencing, old receipt replay,
and rejected missing or altered evidence. A replay of retained official TCE
capture evidence finds 74 documents when its second list is omitted from the
initial reader configuration. This is a replay, not a new live source sweep.

Changing the persistent source recipe was considered, but rejected because it
would revise the reader and unnecessarily invalidate existing reader bindings.
This change has not been deployed.

## Initial-empty follow-up verification

The isolated CPU-only SQLite/capture suite reported:

```text
Ran 23 tests in 7.937s

OK (skipped=5)
```

The five PostgreSQL variants were skipped because this follow-up run had no
PostgreSQL test database. The new capture regression exercises the pending
descriptor first with empty lists and then with populated official capture
content, verifying that the same descriptor gains evidence-backed links.
Inventing provider field names for empty lists was rejected because the empty
response contains no evidence for them. This follow-up is committed only; no
production deployment or shared service changes were performed.
