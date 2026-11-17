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

Dynamic notice handoff (standalone backend experiment; no browser interface or deployment)

The connected handoff_week command reads retained week candidates and verifies their source/page files against the acquisition manifest. It binds an approved printed source URL to the nearest explicit edital and concurso-publico context, retaining exact text offsets, original source identity and content digests. Generic code follows notice-derived institution/event links, dated static HTML rows, supported pagination and public attachment intermediary pages. Event selection requires the notice's edital identity inside the institution context; a shared issuer name alone does not authorize another concurso. Source-level origin/path scopes and cross-source authority edges are explicit in handoff_sources.json, which currently configures only the MG Diário, EMATER and Gestão pilot sources. Runtime code contains no named event IDs, expected-answer URLs or benchmark labels.

Run from the repository root, always writing to a new directory:
  python3 -m rebuild.blind.handoff_week --acquisition docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition --policy rebuild/blind/handoff_sources.json --replay-capture rebuild/blind/fixtures/emater-handoff --output /private/tmp/dentro-handoff-replay-new --start 2026-11-09 --end 2026-11-15

Omit --replay-capture only for a deliberately live bounded acquisition. The command preserves the original candidate bytes and appends compatible, unlabelled attachment candidates. Listing-only discoveries retain their real listing evidence digest, metadata inspection level and null attachment_sha256; a successfully acquired single PDF carries its actual byte digest and body inspection level. Multi-file intermediary publications retain independent attachment digests and metadata inspection level, without an invented aggregate file digest. Bodies are deduplicated by digest; distinct URLs, source edges and notice origins remain in the receipt. A download failure never deletes its dated discovery. Reading or receiving PDF bytes does not establish extraction, eligibility, identity admission or catalog publication.

One run allows at most 12 notices, 24 request allowances, 90 network seconds and 16 MiB of reserved response bytes, with 3 MiB per response, depth 5 and 1,000 link examinations per notice. The shared run request/byte/time budgets decrease across notices; failed transfers conservatively consume their full byte allowance. Successful bodies are cached across notices. Handoff gaps record blocked trust/HTTP routes, invalid or ambiguous dates, missing row dates, unsupported input context and exhausted limits. Redirects, public JSON/form protocols, arbitrary JavaScript, browser execution, and column-interleaved broken URLs are not implemented. Scripts/forms/embedded controls leave an explicit dynamic-coverage gap even alongside successfully read static documents. There is no claim of complete institutional coverage or continuous scheduling.

The retained EMATER regression dynamically discovers three Nov 10 publication links from the old notice and a separately captured official institution/event page; one PDF is acquired and two are deferred at the existing byte cap. It is post-blind evidence and changes no sealed input or blind score. Receipt: docs/verification/dentro-rebuild/c-handoff-discovery.md.

Strongest implementation alternative: a recipe containing the three known event/document URLs. Rejected because it would replay labelled answers instead of discovering future notice-to-event edges. A general browser crawler is also deferred because the repository experiment has no qualified browser runtime; unsupported dynamic content remains an explicit gap.

Regression checks:
  python3 -m unittest rebuild.blind.test_handoff rebuild.blind.test_handoff_week
