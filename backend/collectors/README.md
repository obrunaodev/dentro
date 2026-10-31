# Configured public-source collection

Sources belong to users. The researched JSON inventory in `reference_data` offers geographic and branch-scoped definitions for explicit import into an account. The executable collectors have no publisher inventory, geographical default, banca dictionary, or edition seed. Empty account sources produce no crawler jobs.

The account supplies scopes, states/cities, government branches, search terms, role terms and source definitions. The registry validates these inputs and derives an immutable source identity. Jobs additionally include a canonical research-context hash, so different user queries never share pagination checkpoints. Equivalent jobs can share collection work.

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

HTML uses literal links, optional `include_terms`/`exclude_terms`, `include_root`, `next_label` and `rel=next`. Without listing-specific inclusion terms, it uses the user's search terms. Results and homologation links remain discoverable.

`search_mode: "each"` creates one context-bound, resumable job per publication expression. The alternative of joining every term with a publisher-specific OR operator was rejected because search engines do not share that syntax. The default `combined` mode preserves existing configurations. Entity IDs, date parameters, article paths and document-body mappings are JSON data; the crawler does not dispatch on a publisher name. The municipal shared-platform recipe has been exercised against a live official act, but this does not validate every municipality or certify its historical coverage.

JSON maps `items_path` and `fields` (`title`, `url`, `published_at`, `excerpt`, `institution`, `page`, `journal_id`, `document_url`). `embedded_json_id` selects an explicitly configured script payload. `children_path` traverses a bounded tree; `filters` selects literal field values. `url_template` substitutes scalar row values. This supports unseen formats through user configuration rather than source-name dispatch.

Requests support GET/POST with configured query values and JSON bodies. Safe scalar templates include `{search_terms}`, `{from_date}`, `{to_date}`, `{start_date}`, `{end_date}` and `{page}`. Arbitrary attribute access, expression evaluation, request headers and executable scripts are unsupported. Pagination can use a parameter/start/step/page size, total item count path, or an observed next-link path. `backfill: true` explicitly opts the source into historical date windows.

Spreadsheet configuration selects an exact `sheet`, `header_row`, field mappings and literal row filters. Dates are read only from an explicit mapped column; source identity, dates, role availability and authorization status are never invented from a worksheet name. Original XLSX bytes, worksheet name and row are retained.

`document` can select an HTML class, JSON text/title/institution paths, a mapped PDF page, a CMS container, document kind and explicitly configured isolated-body semantics. Every claimed isolated act retains the configuration in its source provenance. `act_boundary` accepts restricted start/end/ignore patterns; backreferences, lookarounds and repeated groups are rejected. An incomplete or uncertain fragment does not establish an isolated official act.

## Work and coverage guarantees

Every fetched listing and document is archived by SHA-256 before its observations are published. Pagination, document offsets, pending parent work, provenance chains and retry times survive bounded batches. A failed later listing page retains earlier rows and its retry cursor. Forced refresh resets current listing positions while retaining absent-parent work.

Configured listing requests stay within their declared origins. Observed relevant public links may lead to institutions, organizers or storage hosts without any provider registry. Private, local and link-local DNS answers, credential URLs, candidate workflows, nonstandard ports and insecure redirects are rejected. TLS errors are not bypassed and publisher-specific certificates or connection fallbacks are not shipped.

The general catalog's rolling age policy is separate from explicit historical profiling. OCR, JavaScript-only/CAPTCHA portals and unsupported authentication/envelope protocols remain limitations. A completed configured listing is not a claim that all institutions or concursos in a region have been discovered. Official source URLs and format mappings must be supplied by the user; this implementation does not silently substitute a geographic directory or commercial search engine.
