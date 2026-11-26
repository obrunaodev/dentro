# Daily official rechecks and catalog transfer

Use a separate Compose project and explicitly select the `daily` profile. Apply the iaia migrations before enrolling routes. The workers use pinned Python and PostgreSQL runtimes and need no GPU. Run `docker compose --project-name "$PROJECT" --env-file "$WORKER_CONFIG" -f rebuild/automation/compose.yaml --profile daily config --quiet` before starting them on a qualified candidate.

## Enrollment and evidence

- The date-range worker stores one observation per reviewed route and São Paulo calendar day. Its overlap ends on the previous completed day. An unchanged replay reuses the checkpoint and a new daily check retains its own receipts. Root identifiers and reader profiles come from the published registry, so the same command can enroll another authorized root.
- A handoff route follows only its enrolled official notice and permitted órgão and banca paths. Configure its publication window, valid authority dates and public object storage before enrolling it. Revocation stops the next dispatch. A partial or inaccessible check remains visible in the iaia observation table and does not approve or erase a publication.
- The checkout and `/inputs` are read-only. Put the dedicated evidence directory on the iaia NVMe. Use `/inputs/issuers.json` with `{}` if no reviewed intermediate is needed. If a host requires an intermediate, store its pinned `.der` file beside the JSON, using the normal date-range TLS rules.

To enable notice attachment discovery after the Jornal Minas Gerais daily scan, install the reviewed `handoff_sources.json` policy in `/inputs` and set `DENTRO_DAILY_NOTICE_HANDOFF_POLICY=/inputs/handoff_sources.json` for `source-recheck`. The policy grants explicit source relationships and contains no edital IDs. The schedule records `notice_acquisition` after its date-range retries settle. Raw reports, acquired bodies and candidate URLs are retained under `/evidence/notice-handoffs/`, keyed by the checkpoint and policy digests. Dated attachments use the existing direct streamed PDF reader with up to 20 MiB for reviewed institution or attachment scopes, 8 MiB for other approved PDF tasks, 3 MiB for HTML, and 32 MiB across the entire acquisition. `no_scoped_notice` means that the installed source relationships yielded no eligible notice that day. A bounded or blocked acquisition remains incomplete. Acquisition by itself grants no catalog publication authority.

The Federal gazette schedule can also run an independent institution-directory check after its date-range retries settle. Install the reviewed `handoff_directory_sources.json` in `/inputs` and set `DENTRO_DAILY_FEDERAL_DIRECTORY_POLICY=/inputs/handoff_directory_sources.json`. If an approved host needs an intermediate TLS certificate, set `DENTRO_DAILY_FEDERAL_DIRECTORY_ISSUERS` to a dedicated JSON file in `/inputs` using the same pinned issuer rules. This supplements the DOU evidence without changing its observation status. The `institution_acquisition` receipt links to a report under `/evidence/institution-handoffs/`. Each check has a shared 45-second budget and acquires candidates only from the approved Federal institution roots and their declared destinations.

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

## Complete editais from official gazettes

Add `-f rebuild/automation/edition.compose.yaml` to the daily Compose profile and set `DENTRO_EDITION_ARTIFACTS` to a dedicated owner-only iaia directory. The worker reads the settled daily results and their original bodies. Keep the DOU, Jornal Minas Gerais and Belo Horizonte DOM schedules on this same iaia authority. Use the already reviewed issuer certificates for configured sources. The signed receiver and sender must both support 2.4 before approving any of these proposals.

The DOU reader binds the complete published article to consecutive certified printed pages. Jornal Minas Gerais uses the original complete caderno and clips the edital at its printer marker. The Belo Horizonte DOM reader verifies the official act and the original issue's declared size and digest, then proves the opening and terminal printed text. The current readers hold unsupported formats, unresolved continuations and conflicting identities. Retryable missing artifacts back off without blocking other dates.

To follow a checked SEPLAG gallery into the state gazette, pass the `run_id` and `roster_run_id` returned by `rebuild.listings.range_mg_sweep`. Run the command on iaia with the full-edital worker's database and writable evidence directory. A one-off `source-recheck` container provides these mounts and publisher access.

```sh
python -B -m rebuild.listings.range_mg_edition_handoff \
  --gallery-run "$GALLERY_RUN" --roster-run "$ROSTER_RUN" --work /evidence \
  --tls-issuers /inputs/mg-jornal-issuers.json
```

The handoff replays the gallery and reads a publication-date hint from the original edital. It then checks the exact published heading and opening declaration against the state gazette. The gazette checkpoint retains the gallery, document and date evidence. Each match queues acquisition in the normal intake and returns its candidate ID. `next_offset` resumes the selected gallery slice. The approval and release steps below apply to historical references.

The approval command accepts the exact current institution, the original heading and operative opening clause, one complete printed role, and a printed signature date when available. An edital with an explicit year and no signature date preserves the year alone. Keep approvals separate from crawler inputs.

```sh
python -B -m rebuild.listings.daily_edition approve --candidate "$CANDIDATE_ID" \
  --review /inputs/exact-edital-review.json --artifacts /artifacts
```

The regular worker rechecks the evidence and queues one historical reference through the existing signed stream. The intake and outbox share the commit, and the receiver returns its original receipt on retry. Candidate and held states are visible in `dentro_iaia_daily_edition_intake`. If fresh evidence leaves an already-delivered historical reference in doubt, an authority operator must verify its withdrawal. Active admission and additional source formats use their own gates.

## Catalog decisions

- Reconciliation scans bounded batches on a durable PostgreSQL cursor. It enqueues exact withdrawals for captured official authority changes and unavailable replacement reviews. It can enqueue a newly approved replacement from the review ledger after revalidating its authority. Discovery results alone never create an approved offering.
- A state replacement stays hidden after a hold until a new immutable proof verifies both official observations and the same offering scope. A complete scheduled handoff can renew a previous human review when both official renditions, the opening and its annex are unchanged, the reviewed date window covers both new checks, and neither event shows a competing publication. The proof ledger links the human review to the explicitly selected scan. The receiver keeps the evidence timeline and enforces the expiry even if iaia is unavailable.
- The historical-reference worker publishes the first supported DOU reference from a completed exact role and opening review. It leaves selection disabled and holds competing reviews for adjudication.
- Delivery sends catalog envelopes in order over the authenticated transfer network. A lost acknowledgment retries the same immutable event. A private event at the head waits for the existing private sender to deliver it. Neither worker skips that event. Monitor a persistent `held` or a recurring `validation_error` in the worker logs.

The source worker and DOU intake receive the public object storage credential. The delivery worker receives the catalog transfer credential. Reconciliation, daily opening validation and historical-reference publishing receive only the iaia application database credential. The application API needs its own receiving credential and the official transfer feature enabled. The external catalog transfer network must resolve the approved receiver alias `api:8000`. The daily worker profile publishes no ports.

## Local preview release

[`preview.compose.yaml`](preview.compose.yaml) binds the web port to loopback. Set `DENTRO_PREVIEW_ORIGIN` to the browser's stable origin, which can use a different port from the SSH destination. The sibling API can use the existing preview-only application database after verifying schema compatibility. This preserves account sessions and profile changes while the browser route moves.

Before starting the catalog sender, compare the acknowledged message IDs, envelope digests and saved acknowledgments with the receiver's history. Check that the transfer network is internal and has only the intended API alias. If the browser switch fails, restore the previous SSH destination while keeping the new receiver and sender on their current ordered cursor. [Preview release verification](../../docs/verification/dentro-rebuild/preview-automation-release-20261118.md)

## Scope onboarding

Apply both database migrations before enabling `DENTRO_ENABLE_SCOPE_ONBOARDING=1` on the preview API and starting the `scope-onboarding` profile on iaia. Saved preferences and the enabled public pilot contribute anonymous government-scope keys. The onboarding worker reads only those keys through the signed catalog connection and schedules each reviewed root once. Its first observation checks the active indexes and older official publications before switching to the daily overlap. A partial or blocked first observation keeps its coverage gaps in the source receipt.

Scope resolution uses the reviewed territory and power bindings in `rebuild/listings/pilot_sources.json`. A location without qualified roots is recorded as `official_roots_unqualified` in the iaia scope activation table.

## Organizer evidence from archived openings

On iaia, apply the database migrations, then add `-f rebuild/automation/scout-opening.compose.yaml` after the base Compose file when starting `deepseek-source-scout`. The overlay mounts the existing public `DENTRO_RECHECK_EVIDENCE/bodies` directory read-only. Each check starts from a signed opening and retains the evidence for any verified organizer event in the scout’s evidence directory. The PDF check uses the official websites directly and consumes no model calls.
