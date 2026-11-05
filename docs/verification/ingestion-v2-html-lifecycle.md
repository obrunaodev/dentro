# HTML lifecycle facts

Status: implemented and tested locally; not deployed or enabled on production sources.

Owned HTML publications previously completed reconciliation but produced no facts: `_pending_pages()` returned an empty list for every non-PDF document. The actual worker regression failed with `Ran 1 test in 0.628s` / `FAILED (failures=1)`: reopening, registration opening and deadline were all absent.

The fact worker now reads the immutable declared HTML body, processes up to eight logical text ranges per turn, and records cited lifecycle proposals. Catalog projection rechecks the semantic input, current workspace notice, official ownership, publication context and worker lease. A changed input cannot apply the old parsed events. Current parser revision 11 lets the existing fact-refresh producer discover missing HTML facts without repeating downloads or PDF extraction.

HTML citations retain the source URL, original document digest, declared selector, semantic projection digest and character range. `ingestion_page_facts.page` is an internal ordinal for these rows, whose stage is `html`; exported HTML event evidence has no physical `page` field. No synthetic PDF pages or document extraction turns are created.

Explicit conflicting slash-year edital references, or an ordinal reference whose year cannot be bound, keep the proposals unresolved. A role-specific heading also prevents an unqualified closing sentence from finalizing every role. Owning a whole web page is insufficient evidence that its historical notices govern the current concurso.

Verification:

- Feature-only tree `646c0a06dc546a825af37a4e85b884ebaf0d25e9`: `test_ingestion_html`, `test_ingestion_events`, `test_ingestion_facts`, `test_ingestion_fact_refresh`, `test_ingestion_projection`: `Ran 86 tests in 79.245s` / `OK`, with SQLite and PostgreSQL and no skips.
- Final tree `c0a22277b96a7f5c3af22135f7c0c520e670bb41`, including the additional role-heading and unbound ordinal guards: `test_ingestion_html`: `Ran 21 tests in 13.241s` / `OK`, with SQLite and PostgreSQL and no skips.
- Cases exercise actual acquisition, HTML reconciliation, facts and catalog projection, including homologation, mixed editions, bounded continuation, zero PDF extraction turns and rejection of a stale parsed result.

This chunk handles HTML lifecycle evidence only. It does not establish a complete HTML role inventory or employment framework, infer missing dates, or establish nationwide coverage. A single retained text line above 200,000 characters fails explicitly at the parser boundary. Clauses whose meaning depends on several separate rendered lines can remain unconfirmed. Existing browser interfaces are unchanged; the new citation locator is stored in backend event evidence.

Alternative rejected: treating the HTML body as an accepted PDF page would reuse the physical-page parser but create false page citations and hide HTML ownership and edition-boundary constraints.
