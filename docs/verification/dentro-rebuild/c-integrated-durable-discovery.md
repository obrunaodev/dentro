# C3/C4 · Durable retained-notice discovery

**Implemented and locally verified on 2026-11-17.** The existing route-bound listing runner now drives the actual notice handoff reader through atomic PostgreSQL graph checkpoints. This receipt covers implementation and isolated PostgreSQL proof. It does not close complete source-period qualification, continuous polling, the independent Phase C gate or deployment.

## Implemented path

An explicitly reviewed firstparty route enrolls `handoff-v1` inputs: a retained notice, source-level scopes and relationships, an inclusive date window, and the distinct root URLs actually printed in that notice. The ordinary `rebuild.listings.runner.run` API and `--active-route` CLI select the stored current generation and invoke the shared handoff parser. Descendant event/file URLs are discovered from returned HTML, rather than supplied as expected answers. The original standalone directory and sealed acquisition workflows retain their contracts.

Each complete graph task commits the following in one transaction under the current route generation and optimistic listing cursor:

- Exact source bytes in the existing content-addressed `dentro_iaia_institution_document` store, with a digest reference on the listing page.
- Only that task's HTTP receipt and new source edges/gaps, plus changed durable candidate records.
- Acquired-document or explicitly restricted-listing material versions in the existing listing item/version tables.
- The exact remaining task frontier, deduplication hashes and next listing cursor.

The frontier extends the existing listing scan; no separate worker queue or extraction pipeline was added. Raw bodies and accumulated documents are not copied into frontier snapshots. Metadata versions exclude notice positions, listing hashes, additional origins and retrieval times. Definite per-resource failures have an explicit audit step with no invented body digest or accepted document version. Migrations 0031–0034 are additive; earlier migrations were preserved.

Process interruption preserves the exact uncommitted task for resumption. Source failures preserve their discovered candidate and move only that resource to durable deferred work while eligible later files continue. A transient network failure, timeout or HTTP 408/429/5xx receives a 30-second wait after the first failure and a 60-second wait after the second, measured from the actual failed attempt rather than invocation start. The third failure exhausts automatic retry. The existing frontier stores total attempt count, UTC eligibility, retry mode and exhaustion; no separate queue or table was added. At the next invocation, due tasks rejoin the frontier after eligible work drains. A normal early repeat makes no request, and no task is retried again in the same invocation. Definite resource failures, including the response cap, HTTP 403/404 and unsupported responses, remain manual. `--retry-deferred` grants one explicit attempt per deferred resource under the authority fence, preserves the total count, and records the operator grant without resetting exhaustion. A process crash after due promotion retains the exact queued task and its prior counter. Historical failure evidence remains inspectable. SQL and current-route authority failures remain fatal.

The existing event/resource-query authority checks, explicit undated gaps and qualified provider namespaces execute inside the new path. A replacement must be explicitly linked by the independently configured firstparty authority and expose an actual notice-bound scoped event/navigation/document edge. Empty HTML, a JavaScript-only shell, an unrelated privacy link and an unauthorized-only PDF link cannot replace a working route. Source scopes cannot expand during automatic recovery. Replacing or revoking a route rejects stale or in-flight writes.

The integration is backend/API/CLI only; there is no browser interface. Explicit invocations retain task, request, byte, depth/link and time limits. The fixed route window is not silently expanded into continuous coverage. No extraction job, eligibility decision or catalog item follows merely from accepting an observation.

## Local PostgreSQL proof

The parent provisioned a fresh isolated PostgreSQL 16 candidate named `autonomous20261117`. It received only retained public C1/C2/C4 registry/evidence rows, and no old listing scans, routes, private references or test identities. The existing pinned Python runtime connected only as its iaia application role. New tests use unique source keys and remove only their own scan/route rows; content-addressed public evidence remains retained.

Migration output:

```text
PASS: iaia migrations applied=3 total=33
PASS: iaia migrations applied=1 total=34
PASS: iaia migrations applied=0 total=34
```

Focused command, executed through the parent's isolated runtime launcher:

```sh
python3 /tmp/dentro-autonomous-audit-20261117-1050/run_candidate.py iaia -m unittest rebuild.listings.test_durable_handoff rebuild.listings.test_listings rebuild.listings.test_routes -q
```

Output after the final implementation changes:

```text
----------------------------------------------------------------------
Ran 33 tests in 3.444s

OK
```

The seventeen new durable tests prove:

- A real child process exits before its remaining PDF transfer; the first accepted document survives and a fresh connection requests only the remaining PDF.
- A real child process exits after commit without delivering its result; repeating the input advances the next task and coalesces the lost acknowledgment.
- One-task budgets advance the cursor through four distinct tasks without replaying the prefix.
- A fresh unchanged overlap adds zero versions; a backdated extra adds one, once; a further unchanged check adds zero.
- Revocation during an in-flight request rejects its commit and preserves the prior cursor.
- Undated attachments and competing event-query links remain unrequested, with persisted evidence gaps.
- A same-provider alias adds its source origin without another fetch/version, and every page's item count equals its actual item rows.
- A definite oversized file is deferred once, a valid later file is acquired, normal repeat performs no retry, explicit retry is bounded, and a later successful retry accepts the missing document.
- HTTP 503 schedules the exact failed task without blocking independent files; HTTP 403 remains manual.
- A transient historical-navigation failure permits both independent PDFs to complete, performs zero early requests, and retries only the failed branch when due.
- Three failed automatic attempts wait 30/60 seconds and then exhaust; an explicit fourth attempt preserves the total count and audits its operator grant.
- An actual process crash after due-task promotion preserves the exact task and prior retry counter for a new connection.
- A mutable injected clock proves a slow failure at UTC second 1050 waits until 1080, even though the invocation began at 1000; a check at 1079 performs no request.
- An injected PostgreSQL I/O failure after body/page/item/candidate writes rolls back those writes, the frontier and cursor together; the original discovered candidates survive.
- Two workers fetching the same pending task outside SQL locks produce one checkpoint and one replay receipt.
- Independently linked replacement succeeds; empty/JS/irrelevant/unauthorized roots fail before activation, lost activation acknowledgment coalesces and the stale generation stays fenced.

Existing reader and evaluation regressions were also rerun:

```text
Ran 57 tests in 11.786s

OK
Ran 13 tests in 0.009s

OK
Ran 13 tests in 0.038s

OK
```

The 57-reader suite includes retained official EMATER and INB/UFMG replay tests. Their prior observed counts and explicit acquisition limits remain intact. These are retained official captures, not a new live acquisition or a revision to the blind score.

The parent independently ran the actual normal runner with retained official EMATER evidence across three separate connections. The [retained result](evidence/c-durable-official-replay-20261117.json) records one stable scan advancing through six graph checkpoints: three dated publication candidates, one acquired PDF and one accepted version. Two PDFs remain explicitly bounded by the 3 MiB response cap. An independently discovered historical navigation target, `group=303`, is absent from the retained capture and remains a timed automatic retry; it was not converted into a successful empty listing or a fabricated HTTP 404. All three deferred resources survive. An immediate normal repeat performs zero requests and preserves the accepted document/version. This exercises the normal durable path with actual retained official source bytes; it does not establish the missing historical branch, complete source-period coverage or new live acquisition.

Retry attempt counters describe committed attempt outcomes. A process that dies before committing its outcome may repeat that HTTP request after restart, as may competing workers before the optimistic checkpoint. The existing C3 contract fences duplicate effects rather than claiming exactly one physical network request. Crash tests preserve the last committed counter and exact uncommitted task; no lost outcome is fabricated as an accepted or failed observation.

## Historical reporting and limits

Inventory summaries now expose a separate immutable `historical_blind_acquisition` metadata receipt. Its file hashes point to the sealed independent reconciliation, scorer, request-cost record, relevance sample and seal. The archived measurement remains 29/38 independently reviewed publications, nine misses, 25/38 credited by the frozen scorer, 498 requests and 148,590,591 response-body bytes. Two confirmed unrelated downloads / 167,821 bytes remain a manual lower bound; population totals are unknown. Current complete-cohort coverage stays 0/1. Post-blind fixes cannot change this historical result. Runtime reporting reads the small metadata receipt and does not mount or import the answer key.

The strongest alternative considered was a new leased crawl queue carrying complete graph snapshots. It was rejected because the existing route generation and optimistic listing cursor can preserve exact pending work atomically, with separate candidates and digest-addressed bodies. Longer extraction leases remain D2 work.

No live/production database, SSH session, GPU workload, shared service or dependency installation was used. Nothing was deployed. The baseline dirty backend/draft files, unrelated account implementation, original sealed evidence and delivery ledger were not edited by this work. Source-period qualification and independent full Phase C acceptance remain open.
