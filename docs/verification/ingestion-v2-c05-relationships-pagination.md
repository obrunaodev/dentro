# C05 — relationships and directory pagination

Starting commit: `a777f4f`. Ending commit: the commit containing this report. Work was performed in the isolated C05 worktree. The main worktree's unrelated drafts were not modified. No production mutation, deployment, application image, route activation or schema migration was performed.

## Reproduced issues and changes

The previous C05 status receipt stopped at 200 observed institution claims and reported gazette and organizer relationships as unknown. A two-page official-directory fixture with 205 actual parsed rows now returns 200 rows followed by five more. Both the two-page and direct typed-reader paths use a bounded per-directory cursor. The cursor is tied to the saved scope, directory policy and observed directory/listing state; a changed snapshot requires restarting pagination. A direct reader also includes its retained-record head in that check. Downstream authority decisions may still change between requests, so a fresh read is needed for the latest status.

The authenticated endpoints are:

- `GET /api/collection/inventory/{target_id}/institutions?cursor=...&limit=200`: retrieve up to 200 directory claims; use the returned `next_cursor` until null. The target IDs come from `inventory_ledger.directories` in `GET /api/collection/status`. A page can contain fewer than its limit when rows are unresolved or outside the account's scope. The response reports claims, not a national total. Verified entries expose `deduplication_key`, which clients use to combine the same publisher across pages or directories. Unverified claims have no deduplication key because shared identity is not established.
- `GET /api/collection/inventory/relationships?institution_id=...`: retrieve current evidence for a scoped institution. The institution ID is the verified entry's `candidate_id`. The response has separate `gazette` and `organizer` states, items, and continuation cursors. Pass `gazette_cursor` or `organizer_cursor` to continue that role, in batches of up to ten candidate relationships. Relationship data can change while paging; restart from the first page to see newly inserted earlier entries.

The relationship check reuses the current authority, issuer, record and retained-inspection checks. Gazette evidence requires a verified official act or listing tied to the confirmed employer. Organizer evidence requires the institution's current inspected link for that exact concurso. Returned evidence includes the archive key and checksum. An empty result is `unknown`: it does not establish that no Diário Oficial or banca exists. The status receipt indicates whether an on-demand relationship check is available; it does not perform these potentially expensive checks for every institution on each status request. URL query strings and fragments remain omitted from receipt links.

A related regression exposed two different institutions sharing the same official website. Previously, the existing directory consumer marked the second institution approved simply because the publisher URL was already approved. It now leaves a conflicting identity pending, and the ledger does not expose the other institution's candidate ID or deduplication key. The check uses the retained institution name and, within the same directory, the native institution identity; ambiguity remains unresolved rather than creating a second unsupported authority.

## Verification

The final relevant SQLite and PostgreSQL suites passed in a fresh PostgreSQL 16 container with 512 MiB of shared memory:

```sh
docker run --rm -v /tmp/dentro-c05-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e 'DENTRO_TEST_DATABASE_URL=postgresql://postgres:c05test@host.docker.internal:59710/c05test' \
  dentro-ingestion-v2:test python -m unittest \
  test_ingestion_inventory_pagination test_ingestion_inventory_relationships \
  test_ingestion_inventory_ledger test_ingestion_directory test_ingestion_authority

Ran 124 tests in 78.221s

OK
```

A previous run of the same command against the repeatedly reused 64 MiB test container failed with `could not resize shared memory segment` and subsequent PostgreSQL recovery errors (`Ran 124 tests in 80.617s`, `FAILED (errors=6)`). The fresh isolated container passed, as shown above. No production database was involved.

The two-page directory regression suite also passed against the final code and the same isolated PostgreSQL container:

```sh
docker run --rm -v /tmp/dentro-c05-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e 'DENTRO_TEST_DATABASE_URL=postgresql://postgres:c05test@host.docker.internal:59710/c05test' \
  dentro-ingestion-v2:test python -m unittest test_ingestion_directory_two_page

Ran 56 tests in 40.337s

OK
```

A wider earlier run against an intermediate snapshot reported:

```text
Ran 248 tests in 256.330s

FAILED (failures=2)
```

Both failures were `test_parent_inspection_revocation_fences_download_even_while_organizer_remains_approved` on SQLite and PostgreSQL. The same two tests fail on untouched starting commit `a777f4f`: they expect `RouteChanged`. A separate baseline reproduction observed `outcome= superseded`, `network_calls= 0`, and `job_state= cancelled` on both databases. This supports that those two failures are stale exception expectations in that reproduction; it is not a general proof of every download path. The unrelated tests were not changed.

## Limits and release state

Implemented: yes, in the isolated branch. Tested: synthetic fixtures only. Built: no application release image. Deployed: no. Activated: no. No real directory was configured or live-validated. C04 still needs real verified source configuration; C07 remains responsible for pagination and historical coverage of the external directories themselves. The new endpoint paginates Dentro's retained observations, not the publisher's unread pages. Browser presentation remains C16. No national inventory denominator or national coverage claim is made.

The strongest alternative was loading every institution and deriving roles from matching names or domains. It was rejected because it would increase status-request cost and could attribute the wrong official source or banca. Bounded, on-demand checks use retained evidence instead.
