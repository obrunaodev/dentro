# B5 handoff fix verified

The checkpoint now returns the physical page numbers whose exact current decisions were pinned inside its database transaction. Only remaining pages enter CPU ingress. Model ingress remains separate; neither an accepted boolean nor changed text can bypass decision verification.

Regression: selected vision text is pinned, but modifying its text raises RouteChanged. Existing CPU ingress tests still pass: Ran 3 tests in 6.377s, OK.

Original official-source replay: Ran 2 tests in 157.911s, OK. Discovery, source approval, reader qualification, calendar enumeration, acquisition, trusted validation, indexing, admission, parent/annex reconciliation, facts and guarded consultation passed. All 44 owned pages accepted; two units share one workspace; 44 page-fact records were read/verified. The updated receipt records qualified_sample. Other 25 edition pages remain unresolved; full edition and historical coverage are not claimed. No production deployment occurred.

Worker exception audit: worker._process_job catches Exception, records type/message via _fail_job and queue.finish, with bounded queue retries. The prior replay invoked index_edition_cpu directly and bypassed this worker wrapper, explaining its retained running job. No worker change was necessary. The replay now saves exceptions and its archive when it fails.

The replay harness incorrectly rejected the real facts_continued/facts_complete outcomes; it now accepts both while retaining the final fact-count assertion.

Alternative considered: allow model text through CPU ingress. Rejected to preserve the model validation boundary. Earlier incomplete handoff is retained as historical evidence; this report and the qualified receipt supersede its status.
