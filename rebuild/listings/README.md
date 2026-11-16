# Complete-page listing checkpoints and overlapping dates (C3.1–C3.2)

This backend-only module stores public listing scans in iaia PostgreSQL; it has no browser interface and is not deployed. It does not create extraction jobs, infer publisher authority, or repair source aliases.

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
