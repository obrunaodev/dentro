# Complete-page listing checkpoints (C3.1)

This backend-only module stores public listing scans in iaia PostgreSQL; it has no browser interface and is not deployed. It does not create extraction jobs, infer publisher authority, change date overlap policy, or repair source aliases.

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
