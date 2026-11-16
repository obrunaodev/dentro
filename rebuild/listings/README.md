# Complete-page listing checkpoints and overlapping dates (C3.1–C3.2)

This backend-only module stores public listing scans and verified route history in iaia PostgreSQL; it has no browser interface and is not deployed. It does not create extraction jobs or infer publisher authority.

A scan identity hashes `(source_key, listing_key, input_revision)`. The input revision hashes the explicit adapter, operator revision and finite ordered URL sequence. Increment `revision` to start an intentional new observation of the same routes. Resuming the same revision preserves the original complete-page checkpoints; it does not refetch already committed pages. A changed source under an old revision fails conflicting replay rather than replacing evidence.

Fetch and complete-body parsing happen before the short commit transaction. The transaction locks only that scan row, compares its next page and inserts raw bytes, their SHA-256, ordered parsed items and their SHA-256, then advances the cursor. An item uniqueness or other SQL failure rolls everything back. Competing workers may fetch the same page without holding a database lock. The first committed response wins; an identical later response returns a replay receipt without advancing again, and a different stale response is rejected. There is no lease or abandoned lock to recover after a crash. A process crash before commit leaves the whole page retryable; a crash after commit resumes the next page.

`fixture-v1` is a synthetic explicit complete/terminal envelope, not a claimed official protocol. `dom-date-v1` supports the already observed DOM public date lookup: each explicit date response is one entire page containing zero or more editions. It checks every edition's positive ID and exact requested publication date. An empty valid date is a completed page, not inferred end of archive. The last explicit input URL ends the bounded scan. The saved C2.2 November 10 response is reparsed in the tests; continuous historical coverage and live transport qualification are not established here. No opaque API pagination is invented.

Malformed JSON, duplicate keys, failed success envelopes, missing data, invalid later items, unexpected dates and partial fixture envelopes raise an error. The command exits with an error visible to its caller and leaves the current page unresolved: no page row, items or cursor advance is committed. There is no operator dashboard or durable failure queue in this card. Transport failures propagate for retry of that same page. Existing HTTPS capture enforces public DNS, TLS, no redirects, time/byte limits and response types.

Apply migrations with the existing runner, then run the isolated real PostgreSQL tests:

```sh
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
sh rebuild/listings/check.sh
sh rebuild/listings/replay.sh --max-pages 1
sh rebuild/listings/replay.sh
sh rebuild/listings/replay.sh
```

The replay command retains one clearly named synthetic scan, `c31-cli-fixture/three-pages`, for inspection. The first fresh execution commits two items on page 0; the second commits one item on page 1 and an explicit empty terminal page 2; the third commits nothing. Repeating these commands against an already completed fixture returns the stored terminal cursor. Unit database probes use fresh test-owned identities and remove only their own rows. Neither script restarts a database or modifies other services. Both use the existing pinned runtime and iaia app credential only.

For normal execution, supply the iaia database environment accepted by `rebuild.institutions.sync.connect`, then run `python -m rebuild.listings.runner INPUTS --source SOURCE --listing LISTING`. `--max-pages` bounds one invocation; `--replay-directory` explicitly substitutes retained `page-N.json` source bytes for HTTP and still reparses every complete body.

Strongest alternative considered: expiring worker leases with generation tokens. Rejected for this card because a short serialized commit with an optimistic page cursor provides the required stale-worker fence without owning a lease during network calls. Long-running extraction leases remain a separate D2 contract.

## Bounded overlapping observations (C3.2)

`rebuild.listings.window.daily_inputs` builds immutable inputs for the existing `run` API. Its required configuration names an observation key, observation calendar day, inclusive earliest/latest archive bounds, 1–366 lookback days, adapter and URL template containing exactly one `{date}`. Dates use canonical ISO `YYYY-MM-DD`. The inclusive window is `max(earliest, day - (lookback_days - 1))` through `latest`; the latest archive date cannot exceed the observation day. A window with no intersection is rejected rather than silently completed. The resulting date URLs must match the retained configuration exactly. The builder contains no location-specific routes; existing adapters still determine which source protocols are supported.

For example, day `2026-11-10`, earliest `2026-01-01`, latest `2026-11-10`, lookback 3 scans November 8–10; the next daily observation scans November 9–11. Pass a new observation key for each intentional check, including another check on the same day. Keep that key and all inputs unchanged across restarts. The observation metadata participates in the scan hash, so a fresh check can revisit the same URLs while a restart resumes only after committed pages. Calendar dates are explicit operator inputs; there is no timer, inferred timezone or periodic deeper archive scheduler here. A late edition outside the configured overlap is not guaranteed to be discovered; callers must request a deeper bounded observation when required.

Migration 0026 adds `dentro_iaia_listing_edition_version`. Durable edition identity is `(source_key, listing_key, native_id)` independent of scan, date, title or URL. Each distinct canonical full item payload has one SHA-256 version under that identity. An unchanged observed item creates no new version. An extra edition with a different native ID on the same publication date creates its own version. Changed metadata creates an immutable new version under the existing identity; there is no mutable current/latest selection, removal inference or extraction policy. Reappearance of previously observed bytes reuses their version and cannot overwrite corrections. This deliberately treats every item field as material until an adapter-specific narrower material-metadata contract is established.

Page observations, ordered items and raw bytes are still retained on every fresh check, including unchanged checks. Each durable version points to its first scan/page/ordinal; every subsequent occurrence remains traceable in the scan items. Version insertion and the existing raw-page/item/cursor writes commit together. `new_versions` in a page receipt is the number inserted by that commit; identical replay always returns zero. It is a discovery result, not an extraction-job count. No queue exists in this module, so no extraction is scheduled by either changed or unchanged observations. Historical C3.1 item rows are not backfilled: their first C3.2 recheck enrolls durable versions, after which unchanged checks reuse them.

The real PostgreSQL suite includes synthetic DOM-shaped daily responses showing a late extra edition on a previously scanned date, interruption/restart during the overlap, lost acknowledgment, a further unchanged observation, distinct same-date edition IDs, metadata revision history, source isolation and invalid date configurations. These fixture results do not establish live upstream discovery, automatic daily execution or production deployment. C3.3 route replacement and aliases remain outside this module.

## Independently verified route replacement (C3.3)

`routes.register` is explicit trusted configuration enrollment, not automatic authority discovery. Before enrollment an operator must independently establish that the exact `authority_url` is firstparty for this source/listing, and configure the exact anchor text naming its effective institutional scope, the supported adapter, and inclusive authority dates. The code cannot infer institutional authority from a hostname. Registration permanently binds that policy and the original inputs to `(source_key, listing_key)`; conflicting registration fails. No proposal can supply a replacement authority policy. The initial registered route is an explicitly trusted baseline, not a newly proven move.

`routes.recover` snapshots that policy and generation, closes its read transaction, then uses the existing public HTTPS guard to fetch the independent authority HTML and every explicit candidate page. Each candidate must appear as an exact resolved anchor URL with the configured exact whitespace-normalized scope text. The authority URL cannot prove itself. Shared hosting, redirects, unrelated links, a candidate's self-asserted JSON, and successful parsing alone are insufficient. The verification day and all date-reader archive dates must fit the configured effective interval. Supported protocols are explicit complete-page fixture envelopes and the known `success/data/id/dt_publicacao` date-JSON protocol. `date-json-v1` uses an explicit `{date}` URL template, with no location or host branch; changing URL shape does not invent another response schema. Every complete replacement body is reparsed before activation. Unsupported schemas remain unresolved.

Activation takes one short row lock, compares the expected generation, archives exact evidence bytes in the existing content-addressed `dentro_iaia_institution_document` store, appends digest/URL references to history and changes the active inputs atomically. Raw bodies are not copied into history. Each body is limited to 3 MiB and a complete verification to 24 MiB. The original route, all earlier activations, revocations, raw evidence and scan pages remain traceable; aliases are historical references, not automatically followed URLs. No candidate search, retry scheduler or browser interface is implemented.

Route-bound scans include the generation in their identity. Both scan opening and page commits lock/check the current route before accepting writes. Replacing or revoking a route fences old workers and old-page replay; an input file without the binding cannot bypass an enrolled route. Fresh observation/revision metadata may change while the verified exact URL sequence and reader configuration stay fixed, creating another scan but reusing durable edition versions. Changing URLs requires another verification. A delayed proposal cannot undo revocation or another activation. A lost activation receipt replays only against the immediately succeeding identical proposal, without another history entry. A caller starting a later intentional transition must supply the current generation.

The CLI is backend-only:

```sh
python -m rebuild.listings.routes register --source SOURCE --listing LISTING --policy REVIEWED_POLICY.json --inputs ORIGINAL_INPUTS.json
python -m rebuild.listings.routes recover --source SOURCE --listing LISTING --generation 1 --inputs REPLACEMENT_INPUTS.json --day 2026-11-16
python -m rebuild.listings.runner --source SOURCE --listing LISTING --active-route
python -m rebuild.listings.routes revoke --source SOURCE --listing LISTING --generation 2 --reason 'Explicit withdrawal reason'
sh rebuild/listings/check.sh
sh rebuild/listings/route-replay.sh --fresh
sh rebuild/listings/route-replay.sh
```

`--active-route` reads the stored inputs and generation. Programmatic `run(..., route_generation=...)` also supports a fresh observation of the same verified routes. `--replay-directory` explicitly substitutes retained source bytes at the transport boundary; it does not bypass authority-link or body parsing. The normal CLI fixture uses only reserved `example.org` hosts and synthetic HTML/JSON, retains `c33-cli-fixture/moved`, and proves old/new routes, lost-receipt replay and one durable edition. `--fresh` resets only that named synthetic fixture; ordinary replay retains it. No actual official URL move, live-source qualification, deployment, extraction scheduling or C4 coverage is claimed.

Strongest alternative considered: accepting a redirect or same-host JSON response as a replacement. Rejected because transport reachability and a parseable envelope do not prove institutional scope or authority. This implementation requires a separately configured firstparty page explicitly linking the replacement, and a supported complete reader before atomic activation.
