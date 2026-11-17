This is an isolated bounded acquisition and offline evidence reader, not a continuous production crawler.

Only the neutral roots/dates manifest was an acquisition input. Live HTML/JS and exact-day lists supplied descendant routes/IDs. The replay plan records each actual URL and its parent; it is a frozen, finite replay of discovery already performed, not fresh route discovery. Changing remote JS/routes requires an operator to inspect the official root-supported replacement and update the plan. No expected-answer fixture, private verification report or independent named-item search was read.

Verify sealed evidence without a network call:
  python3 rebuild/blind/acquire_week.py --verify docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition

Replay live requests into a NEW directory (never the sealed evidence directory):
  python3 rebuild/blind/acquire_week.py --plan docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition/replay-plan.json --output /private/tmp/dentro-c-replay
  python3 rebuild/blind/extract_pdfs.py /private/tmp/dentro-c-replay
  python3 rebuild/blind/package_week.py --scratch /private/tmp/dentro-c-replay --output /private/tmp/dentro-c-replay-sealed --manifest docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json

Replay uses Python stdlib/curl; complete PDF text extraction uses the installed macOS Swift/PDFKit. No package installation is needed. The anonymous MG portal token is obtained exactly as the public JS does, kept only in memory, restricted to its exact origin, and never archived. HTTP retries/failed routes in the frozen plan remain visible; replay does not imply the remote responses will be identical.

Screening covers every retained DOU namespace, all MG cadernos and all BH sumários/PDF pages, using a generic accent-normalized lifecycle vocabulary. Candidates are deliberately unlabelled and broad, including ambiguous employer, literary and procurement hits. No issuer geography proves federal workplace. MG and residual BH page locators can contain several acts; null titles/issuers avoid invented identities. Full page text is retained; first excerpts do not bound screening. Body follow-ups were partial and are distinct from metadata screening.

Publisher listing completeness requires exact requested date/section identities and all advertised extras; it does not mean complete relevance, institutional coverage, admission, workplace or act identity. Each date/root coverage row states the scope. Institutional discovery follows a finite direct-index fan-out and three sorted executive-directory institutions, never an exhaustive national crawl.

Strongest alternative considered: publisher-only acquisition. Rejected because neutral institutional indexes expose independent routes; the small deterministic fan-out remains explicitly partial.
