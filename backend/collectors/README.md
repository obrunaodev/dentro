# Configured public-source collection

PostgreSQL owns the shared source registry. Versioned files in `reference_data` initialize it and stage reviewed reader recipes. The executable collectors have no publisher inventory, geographical default, banca dictionary, or edition seed. Empty account sources produce no crawler jobs.

The account supplies government levels, powers, and locations. The server supplies researched IT terms and selects compatible sources automatically. The registry validates definitions and derives an immutable source identity. Jobs additionally include a canonical research-context hash, so different user queries never share pagination checkpoints. Equivalent jobs can share collection work.

A source definition contains `label`, `url`, `adapter`, `jurisdiction`, `branch`, `role`, `geography`, `allowed_hosts`, `path_prefix`, `config` and `enabled`. The server derives `id`; submitted IDs confer no authority. Jurisdiction is federal/state/municipal. Branch is executive/legislative/judiciary/independent. Source role is gazette/institution/authorization. Municipality sources require the user's state and municipality identity.

## Module responsibilities

- `registry.py`: definitions, account selection and context-bound job identities.
- `source_config.py`: declarative configuration validation.
- `protocols.py`: HTML/JSON listing mappings, scalar templates and public request construction.
- `spreadsheet.py`: bounded XLSX parsing and literal sheet/row provenance.
- `transport.py`: HTTPS authority normalization, public DNS address pinning and normal certificate validation.
- `sources.py`: content archive, bounded batches, frozen cursors, cached listings and collection results.
- `document_html.py` / `evidence.py`: visible content scopes, link-card context and literal evidence passages.
- `documents.py`: archived documents, observed link traversal, PDF extraction, provenance and resumable child inventories.
- `gazette_acts.py` / `lead_pipeline.py`: configured publication boundaries and separately located act leads.
- `pending.py` / `history.py`: retained retry work and explicitly requested historical references.

## Declarative adapters

HTML uses literal links, optional `include_terms`/`exclude_terms`, `include_root`, `next_label` and `rel=next`. Publication vocabulary, year archives and previous-publication navigation remain discoverable even when their labels do not contain the complete search phrase. WordPress `next page-numbers` links also advance pagination. Job titles are not an acquisition filter.

`listing_tag` or `listing_class` limits links and embedded resources to a declared content area. `document.html_tag` and `document.html_class` scope document text independently. Missing declared sections fail explicitly. Nested sections retain their remaining content. Unlabeled navigation icons are not organizer evidence; literal URLs printed in document text remain discoverable. Publication vocabulary prioritizes related-page traversal without changing persisted PDF inventory offsets.

`search_mode: "each"` creates one context-bound, resumable job per publication expression. The alternative of joining every term with a publisher-specific OR operator was rejected because search engines do not share that syntax. The default `combined` mode preserves existing configurations. Entity IDs, date parameters, article paths and document-body mappings are JSON data; the crawler does not dispatch on a publisher name. The municipal shared-platform recipe has been exercised against a live official act, but this does not validate every municipality or certify its historical coverage.

JSON maps `items_path` and `fields` (`title`, `url`, `published_at`, `excerpt`, `institution`, `page`, `journal_id`, `document_url`). `embedded_json_id` selects an explicitly configured script payload. `children_path` traverses a bounded tree; `filters` selects literal field values. `url_template` substitutes scalar row values; `template_fields` names scalar values located at nested JSON paths. Recipes configure formats without source-name dispatch.

Requests support GET/POST with configured query values and JSON bodies. Safe scalar templates include `{search_terms}`, `{from_date}`, `{to_date}`, `{start_date}`, `{end_date}` and `{page}`. Date suffixes `_br` and `_dmy` produce slash- and dash-separated Brazilian dates. `date_partition: "day"` iterates `{publication_date}` through a frozen window, including days without an edition, and resumes after interruptions. Arbitrary attribute access, expression evaluation, request headers and executable scripts are unsupported. Pagination can use a parameter/start/step/page size, total item count path, an observed next-link path, or `cursor_fields` copied from the last JSON row. Repeated cursors fail explicitly. `backfill: true` opts the source into historical date windows.

`public_session` defines a public, credential-free POST endpoint and the returned token's JSON path. Tokens remain in bounded process memory, expire after five minutes, and are renewed once after HTTP 401. They are never archived, put in source configuration, or sent to another host. This does not support logging into private publisher accounts.

Spreadsheet configuration selects an exact `sheet`, `header_row`, field mappings and literal row filters. Dates are read only from an explicit mapped column; source identity, dates, role availability and authorization status are never invented from a worksheet name. Original XLSX bytes, worksheet name and row are retained.

`document` can select an HTML class, JSON text/title/institution paths, a mapped PDF page, a CMS container, document kind and explicitly configured isolated-body semantics. `container: "json_base64"` with `base64_path` extracts a PDF or CMS-wrapped PDF from a JSON response, preserving the original response and derived PDF separately. CMS extraction makes no signature-validity claim. Every claimed isolated act retains the configuration in its source provenance. `act_boundary` accepts restricted start/end/ignore patterns; backreferences, lookarounds and repeated groups are rejected. An incomplete or uncertain fragment does not establish an isolated official act.

## Work and coverage guarantees

Every fetched listing and document is archived by SHA-256 before its observations are published. Pagination, document offsets, pending parent work, provenance chains and retry times survive bounded batches. A failed later listing page retains earlier rows and its retry cursor. Forced refresh resets current listing positions while retaining absent-parent work.

Four-year historical enumeration uses `inventory_only`: list and archive the search pages, persist every eligible publication as a pending parent, and advance the historical date window independently of PDF processing. Regular collection resumes those parents even after they disappear from the latest listing. Historical jobs share automatic collection priority with daily work to avoid starvation; explicit user refresh retains higher priority. A completed historical search window means its configured listing pages were enumerated, not that all documents were extracted.

Version 2 historical checkpoints re-enumerate version 1 search windows with the corrected navigation rules, including windows previously marked complete. Existing observations, documents and pending work are retained.

Isolated official acts can introduce institutional source candidates before IT assessment. Each candidate retains the official act URL, archive fingerprint and observed authority link; source validation and authority assessment still precede activation. Compound institution acronyms can establish exact hostname-label matches without a publisher dictionary. Literal URLs visible in HTML can establish an observed link; script text cannot. PDF extraction runs for all collected roles, and catalog IT classification requires completed document extraction.

The supplemental TLS certificate bundle has a `tls_provenance.json` manifest with issuer download URLs and DER fingerprints. It repairs incomplete public server chains without disabling hostname verification, system roots or public-address checks.

Configured listing requests stay within their declared origins. An external link alone no longer authorizes collection. Explicit institution identity or an organizer declaration must connect its website to a configured official publisher. Exact document links from authorized institutions/organizers may use storage hosts; the rest of that host is not authorized. Social platforms and unproven third-party sites are excluded. Saved cursors are re-authorized before network requests, and authority records retain the parent URL and literal evidence. Cross-host redirects are rejected except the same host with/without www. Private, local and link-local DNS answers, credential URLs, candidate workflows, nonstandard ports and insecure redirects are rejected. TLS verification remains enabled; a checked public intermediate CA bundle supplements incomplete server chains. The default User-Agent identifies Dentro as a crawler using a complete compatibility header; operators can set `DENTRO_CRAWLER_USER_AGENT`.

The general catalog's rolling age policy is separate from explicit historical profiling. Sparse PDF pages use bounded Portuguese/English CPU OCR with cached page results; unreadable pages remain explicitly partial. JavaScript-only/CAPTCHA portals and unsupported form protocols remain limitations. A completed configured listing is not a claim that all institutions or concursos in a region have been discovered. Discovery, source assessment, and URL repair run in workers; users do not need to supply source URLs or reader configuration.
