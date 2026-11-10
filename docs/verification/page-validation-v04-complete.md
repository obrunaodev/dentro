# V04 — Queued validation integration completed in isolation

Date: 2026-11-10. Base `8cd73c3`, branch `codex/page-validation-v04`. Started 14:06 -03; completed within the 45-minute ceiling. This receipt supersedes the incomplete V04 checkpoint receipts. No production deployment, GPU changes or other drafts were modified.

## Implemented contract

- `enqueue_validation` pins content-addressed vision/native candidates, document/page, source-record revision and payload hash, policy metadata, source ownership fence and expected selection generation. Identical requests coalesce, including completed and exhausted requests; source ownership epochs produce distinguishable requests. New desired policy/candidate requests supersede older requests for that source/page.
- The existing worker dispatches `ingestion_validation`; its dedicated `page-validation` consumer checks restricted database permissions before claiming work. The opt-in compose override uses a separate validator database URL and CPU resources only.
- Runtime policy identity fingerprints the assessment code, pypdf/Poppler/Tesseract versions and OCR language configuration. The handler refuses a request whose policy differs from its installed policy.
- The handler runs the fixed CPU child through existing fair admission and the independent supervisor. Input JSON is private; archived PDF bytes are digest-checked. Fresh OCR uses a private empty cache. Unavailable tools/archive/OCR defer without spending retry budget; malformed child output follows existing bounded retries. A launched process without confirmed exit retains its physical slot.
- A short transaction rechecks durable job identity/lease, route ownership, request identity, candidate hashes, native page, source record, policy, desired target and selection generation. It serializes even a previously absent selection slot, inserts immutable worker evidence and decision, advances selection, records one downstream outbox event and acknowledges the job together. OCR output and regenerated positional proof are retained in the content-addressed evidence; native candidate and worker evidence are decision dependencies.
- The database provisioning script assigns distinct existing restricted login roles to application and validator groups. It rejects table-owner membership, superuser/role-administrator logins, shared application/validator login and conflicting inherited/direct write permissions. The ordinary application login cannot write decisions, selections, worker evidence or validation outbox. Validator history records have no UPDATE/DELETE permission. The validator can update queue and supervisor bookkeeping required by its handler. SQLite remains functional test storage and does not demonstrate PostgreSQL role security.

## Verification

A disposable PostgreSQL 16 instance on an unpublished Docker network and the existing CPU runtime image were used. Separate password-authenticated application and validator login roles were provisioned for each PostgreSQL fixture; these tests no longer rely on owner connections with `SET ROLE` to exercise runtime behavior. Owner connections are used only for fixture setup and explicit failure/tampering injection.

Final code run, original private PDF/response supplied read-only:

```text
python -m unittest test_page_validation_jobs test_page_validation_store test_page_validation_cpu test_page_validation_proposal test_positional_url_evidence -q
Ran 74 tests in 50.261s

OK
```

Compatibility run earlier in this wave, including previous verifier and CPU admission/supervisor cases:

```text
python -m unittest test_page_validation_jobs test_page_validation_store test_page_validation_cpu test_page_validation_proposal test_positional_url_evidence test_ingestion_gazette_reverify test_ingestion_admission_pool -q
Ran 243 tests in 185.504s

OK
```

The final targeted run follows the last handler/input-locking refactor and includes the additional regressions. Neither run reported skipped tests. The official-page worker test uses the real PDF and retained response but synthetic source-record attribution; it proves validation/commit behavior, not official listing discovery or full catalog publication.

Covered: duplicate/exhausted request coalescing; stale source, candidate, policy, desired target and lease; source/policy changes between supervised computation and commit; two PostgreSQL jobs racing the empty selection; injected failure at acknowledgement rolling back decision/evidence/selection/outbox; duplicate completion after commit; actual restricted-login supervisor execution; malformed output exhaustion; dependency waiting; unconfirmed physical exit; refusal of application-supplied acceptance; denied direct application writes and denied validator history overwrites. The acknowledgement trigger is deterministic transaction-failure injection, not a claim that an actual server power failure was tested.

`git diff --check` and Python compilation passed. `docker compose -f compose.yaml -f deploy/page-validation.override.yaml config --quiet` passed using fixture environment values. No packages or model weights were added.

Earlier failed runs identified a PostgreSQL row-lock permission requirement and a missing stage field after compacting request fingerprints. Both were corrected; the final run above passes.

## Integration and deployment boundaries

V04's backend queue/worker/commit/permissions implementation is complete and tested in isolation. Consumer adoption remains V05–V07: existing caches, planners, facts and chat do not yet resolve the new decisions. The transaction's downstream handoff is the durable `page_validation_outbox` event; bounded consumer invalidation/replay is V08. No browser interface, current-catalog refresh, full-edition acceptance or production permission change is claimed here.

Deployment stays behind the plan's later rollout gates. The deployment operator must migrate the schema using owner credentials, provision separate non-owner runtime logins, run `deploy/maintenance/provision_page_validation.py --application-login <login> --validator-login <login> --schema <schema>` under the migration-owner `DATABASE_URL`, use the restricted application URL as the normal stack's `DATABASE_URL`, and set `DENTRO_VALIDATOR_DATABASE_URL` for the opt-in validation worker. Passwords are managed outside the script; it does not print them. Rerun provisioning after migrations that introduce runtime tables. Do not give the application login validator membership or retain the migration-owner URL in running services.

Strongest alternative: expose a SECURITY DEFINER decision-writing function to the shared application login. Rejected because that would still need an independently enforced worker identity and would duplicate the Python transaction's evidence checks in SQL. Separate restricted worker credentials provide the database enforcement while keeping computation outside locks.

Touched files: `document_stages.py`, `page_validation_jobs.py`, `page_validation_inputs.py`, `page_validation_policy.py`, `page_validation_proposal.py`, `page_validation_schema.py`, `page_validation_worker.py`, `worker.py`, `test_page_validation_jobs.py`, `deploy/sql/page-validation-roles.sql`, `deploy/maintenance/provision_page_validation.py`, `deploy/page-validation.override.yaml`, and this receipt.
