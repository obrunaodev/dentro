# Daily official rechecks and catalog transfer

Use a separate Compose project and explicitly select the `daily` profile. Apply the iaia migrations before enrolling routes. The workers use pinned Python and PostgreSQL runtimes and need no GPU. Run `docker compose --project-name "$PROJECT" --env-file "$WORKER_CONFIG" -f rebuild/automation/compose.yaml --profile daily config --quiet` before starting them on a qualified candidate.

## Enrollment and evidence

- The date-range worker stores one observation per reviewed route and São Paulo calendar day. Its overlap ends on the previous completed day. An unchanged replay reuses the checkpoint and a new daily check retains its own receipts. Root identifiers and reader profiles come from the published registry, so the same command can enroll another authorized root.
- A handoff route follows only its enrolled official notice and permitted órgão and banca paths. Configure its publication window, valid authority dates and public object storage before enrolling it. Revocation stops the next dispatch. A partial or inaccessible check remains visible in the iaia observation table and does not approve or erase a publication.
- The checkout and `/inputs` are read-only. Put the dedicated evidence directory on the iaia NVMe. Use `/inputs/issuers.json` with `{}` if no reviewed intermediate is needed. If a host requires an intermediate, store its pinned `.der` file beside the JSON, using the normal date-range TLS rules.

From the isolated source worker environment, run the existing enrolling commands with explicit route input and due dates. `pause` and `resume` control a single stored schedule key.

```sh
python -B -m rebuild.listings.daily enroll-range \
  --roots /inputs/roots.json --root "$APPROVED_ROOT" --lookback 2 --due "$LOCAL_DAY"
python -B -m rebuild.listings.daily enroll-handoff \
  --source "$APPROVED_SOURCE" --listing "$APPROVED_LISTING" --due "$LOCAL_DAY"
```

## Daily DOU qualification

The intake worker reads the settled DOU schedule and its retained listing bodies on the same iaia authority. Use the same `DENTRO_RECHECK_EVIDENCE` directory for both workers. The intake worker mounts it read-only. Its runtime also needs the existing Poppler and pypdf readers. The first supported scope is a regular Section 3 publication explicitly classified as a public competition edital.

The worker captures an exact official PDF when the retained listing and printed title agree. Each DOU publication ID has one intake row. Overlapping daily checks preserve its first exact checkpoint. A changed title, date, issuer, printed locator or official article URL marks the occurrence as conflicted. The recorded capture remains available for review. Discovery cannot approve an issuer or create a catalog row.

An authorized operator can record an exact issue policy after checking the issuer and the source. The policy must match the listed title and issuer, printed location and the captured PDF digest. The same approval can be replayed.

```sh
python -B -m rebuild.listings.daily_qualification approve \
  --publication "$PUBLICATION_ID" --policy /inputs/exact-issue.json \
  --reviewer "$REVIEWER" --reason "$REVIEW_REASON"
```

The worker revalidates the current directory and exact publisher qualification, rehashes the PDF in public evidence storage, and runs the existing native reader. States and identifiers are recorded in `dentro_iaia_daily_dou_intake`. The worker retries a failed stage up to five times. A held occurrence or competing publisher policy requires independent adjudication.

`catalog-daily-opening` checks each qualified intake against the approved exact heading, a single complete role caption and the original native page geometry. It assigns the typed opening and role and queues a historical reference on the existing signed lane. Its status remains in the same intake ledger. Selection stays disabled. Start this worker after upgrading any existing `catalog-references` process to the same release, so both publication paths check for intake conflicts. Keep one delivery sender for the lane.

## Catalog decisions

- Reconciliation scans bounded batches on a durable PostgreSQL cursor. It enqueues exact withdrawals for captured official authority changes and unavailable replacement reviews. It can enqueue a newly approved replacement from the review ledger after revalidating its authority. Discovery results alone never create an approved offering.
- A state replacement stays hidden after a hold until a new immutable proof verifies both official observations and the same offering scope. A complete scheduled handoff can renew a previous human review when both official renditions, the opening and its annex are unchanged, the reviewed date window covers both new checks, and neither event shows a competing publication. The proof ledger links the human review to the explicitly selected scan. The receiver keeps the evidence timeline and enforces the expiry even if iaia is unavailable.
- The historical-reference worker publishes the first supported DOU reference from a completed exact role and opening review. It leaves selection disabled and holds competing reviews for adjudication.
- Delivery sends catalog envelopes in order over the authenticated transfer network. A lost acknowledgment retries the same immutable event. A private event at the head waits for the existing private sender to deliver it. Neither worker skips that event. Monitor a persistent `held` or a recurring `validation_error` in the worker logs.

The source worker and DOU intake receive the public object storage credential. The delivery worker receives the catalog transfer credential. Reconciliation, daily opening validation and historical-reference publishing receive only the iaia application database credential. The application API needs its own receiving credential and the official transfer feature enabled. The external catalog transfer network must resolve the approved receiver alias `api:8000`. The daily worker profile publishes no ports.

## Local preview release

[`preview.compose.yaml`](preview.compose.yaml) binds the web port to loopback. Set `DENTRO_PREVIEW_ORIGIN` to the browser's stable origin, which can use a different port from the SSH destination. The sibling API can use the existing preview-only application database after verifying schema compatibility. This preserves account sessions and profile changes while the browser route moves.

Before starting the catalog sender, compare the acknowledged message IDs, envelope digests and saved acknowledgments with the receiver's history. Check that the transfer network is internal and has only the intended API alias. If the browser switch fails, restore the previous SSH destination while keeping the new receiver and sender on their current ordered cursor. [Preview release verification](../../docs/verification/dentro-rebuild/preview-automation-release-20261118.md)
