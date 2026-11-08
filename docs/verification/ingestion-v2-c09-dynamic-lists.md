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
This applies to an already established C09 heading-bound event reader; it does
not create a reader for an event whose initial document lists are all empty or
add support for arbitrary nested lists or other organizer protocols.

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
