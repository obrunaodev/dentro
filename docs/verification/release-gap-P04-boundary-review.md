# P04 boundary review

Found and fixed: initial cursor zero silently omitted explicitly imported observation IDs <= 0. New runs now start before the smallest retained ID. The captured upper bound and restart semantics remain unchanged. Existing checkpoints are deliberately not rewritten; an already completed run needs a new run ID to examine previously excluded imported rows.

Alternative considered: reject nonpositive historical IDs. Rejected because both underlying databases can retain these IDs and silently skipping their evidence is incorrect.

Added a regression inherited into SQLite and PostgreSQL for IDs -5, 0 and 1 across three turns. Full backfill suite result:

```text
Ran 26 tests in 5.070s

OK
```

`git diff --check` passed. Only the disposable local test database/client were used; the database is stopped. No live data, running application services or previous drafts were modified. P05 was not started because the review found a P04 defect. This is a focused boundary review, not proof that every possible edge case has been exhausted.
