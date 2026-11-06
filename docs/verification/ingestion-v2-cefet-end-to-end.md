# CEFET-MG original edital replay

Implemented and tested locally, not deployed. The original official listing, edition page and 76-page opening PDF are replayed from previously archived HTTP responses. Only network responses are substituted; the actual validation, listing, inspection, admission, CPU extraction, fact, projection and authenticated discovery API paths run. No GPU or production service is used.

The source identified the edition and downloaded the original PDF. It found its explicit IT job on page 3 and returned the edition through `/api/discoveries` with the page citation. The decision is preliminary: original publication date, employment regime and workplace are not established by this replay. It is not evidence that the competition is currently open, an active catalog publication, nationwide coverage, or a production rollout.

The parser previously missed numbered headings such as `3.3 CARGO 3: ...`; original-PDF and synthetic regressions both failed before the fix. It now recognizes a numbered role when its section also contains education and initial salary fields. Empty or wrapped next-role headings stop the previous section so their regime cannot be borrowed. Parser policy 13 schedules re-evaluation of retained text.

Frozen tree `ce255310102bd258465b0e7fe709e2e9110165ce` ran the role cases and the complete replay against SQLite and PostgreSQL: `Ran 16 tests in 40.132s` and `OK`. An independent review reproduced and verified the wrapped-heading boundary fix. Requiring every role to have a vacancy-table heading was rejected because the original edital separates numbered job descriptions from that heading.
