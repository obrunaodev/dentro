# C12 registration-date repair

Readable registration ranges now support a closing hour following “até às”. A
schedule-table row describing an hour on the last day applies that hour only to
the closing date; it no longer converts the opening date into a deadline.
Administrative cargo-choice paragraphs no longer invalidate an otherwise global
registration paragraph. Actual scoped events and explicit cargo headings remain
conservative. Fact parser revision 16 requests reparsing retained pages without
redownloading or re-extracting their PDF bytes.

The isolated lifecycle/event regression run reported 69 tests in 0.201 seconds,
all passing. The complete original IFMG PDF replay now stores global opening
13 October 2026 at 00:00 and closing 13 November 2026 at 18:00, consistent across
both original passages. Its decision no longer reports conflicting events.
The acceptance probe still fails because no IT role facts are available.

No code was deployed. Inferring a global registration scope from every generic
registration sentence was rejected: named-role headings still need to constrain
subsequent dates.
