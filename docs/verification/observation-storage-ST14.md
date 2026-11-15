# ST14 — Partial: provisioning hardening; cutover remains blocked

Baseline `c4be2aa`; 2026-11-15, 18:26:04–19:11:04 UTC maximum window.
**ST14 is not complete. Do not advance its release gate or enable normalized
storage based on this receipt.** No live grants, schemas, credentials, modes or
service configuration were changed. Other drafts and original data remain intact.

## Demonstrated provisioning defect and fix

`deploy/sql/page-validation-roles.sql` grants application DML on every table.
Running it after storage schema installation consequently undoes storage-owner
restrictions on control, pins and content tables. Existing immutable-body
triggers are insufficient: they do not make control updates or new content
insertion owner-only. Rerunning provisioning must not reopen those rights.

The script now explicitly removes storage INSERT/UPDATE/DELETE/TRUNCATE/
REFERENCES/TRIGGER privileges from PUBLIC, application and validator roles,
then restores their read access. Application INSERT on generation listing keys
and immutable operation receipts is deliberately retained for canonical inline
writes. Those append-only records do not grant blob/control/manifest mutation or
validation decisions. No migration role or trusted write function is invented.

The strongest simpler alternative was granting a new migrator unrestricted
storage updates. It was rejected because a valid alternate root could then be
attached directly to an old observation without proving a lossless rebind.
Owner credentials do not qualify as a runtime privilege boundary either.

## PostgreSQL evidence

Isolated root: `/home/iaia/dentro-st14-20261115T190400Z`.
Local receipts: `/private/tmp/dentro-st14-20261115`.
Existing images only; private PostgreSQL 16.14, no published ports or GPUs.
Database capped at 0.5 CPU/768 MiB; read-only-source test runners at 1.5 CPU/3 GiB,
with nine-minute caps. No packages were added.

```text
complete.log:
Ran 12 tests in 20.641s
OK

final.log:
Ran 4 tests in 7.186s
OK
```

The initial selected run includes existing publication fences for compaction,
source revocation, changed selections, removed evidence, expired lease and newer
request preservation. These are not a claim that ST14's complete simultaneous
two-connection race matrix passed. The four new tests qualify repeated role
provisioning, actual SQL mutation denial for both roles, separate validation
authority, and a successful canonical small-inline application write after the
restriction. Both runs have no skips; their counts overlap.

One test deliberately records the **remaining** raw-reader exposure: application
SELECT still returns a physical template containing null text. A green result
there means the exposure was reproduced, not that it was fixed. Tests use
SET LOCAL ROLE on a private owner connection; actual isolated login, membership,
ownership and complete positive migration-runtime qualification remain undone.

## Runtime credential inspection (read-only)

Sanitized inspection of running Dentro containers found the API, scheduler,
collection/preparation/catalog/publication/validation and other workers using
the same `dentro` database account. No passwords or connection URLs were printed.
The container list/role metadata was read only; no sessions were terminated or
credentials changed. Shared credentials must be separated on the isolated
candidate before claiming a legacy-process or validator privilege fence.
An actual read-only connection inside `dentro-api-1` returned
`('dentro', True, True)` for `current_user, rolsuper, rolcreaterole`.
The live API therefore demonstrably uses a superuser/role-creating account.
The sanitized worker inventory proves matching account names; endpoint and
credential equality across every worker still needs candidate inventory proof.

## Remaining work — same ST14, not an approval to move forward

1. **Trusted storage write boundary (45 minutes).** Specify and implement the
   narrow PostgreSQL interface for canonical append and lossless rebind/reverse.
   Ordinary runtime roles must not receive arbitrary binding/content/control
   updates. Keep codec preparation outside locks; verify exact root/hash/raw
   identity and current generation at commit. Preserve owner bootstrap and all
   existing validation algorithms. Acceptance: non-owner positive inline,
   normalized, conversion and reverse workflows pass; direct alternate-root,
   forged projection, manifest/blob and generation mutations fail to commit.
   Stop if this requires changing validation/ownership algorithms.
2. **Candidate-only login separation (45 minutes).** Provision distinct
   non-superuser runtime, migration, validator and maintenance logins on the
   private candidate, with schema ownership held by a NOLOGIN owner. No live
   password rotation, service restart or shared-host change is authorized here.
   Application startup must use its existing current-fingerprint path; schema
   maintenance remains owner work. Revoke/fence obsolete candidate credentials
   and verify inherited memberships, owner rights, SECURITY DEFINER search paths
   and actual login connections. Inspection found the binding trigger currently
   checks exact current_user names, so inherited/custom application logins need
   explicit negative tests; do not assume the exact-name check covers them.
3. **Complete authority/race qualification (45 minutes).** Under those actual
   candidate logins run two-session migration/assessment, source revocation,
   new-request, shared-root, rollback and expired-lease cases. Deliberately seed
   corrupt/missing content as private maintenance only; catalog/chat/legacy paths
   must withhold it and preserve independent valid evidence. A writer cannot
   create validation decisions, remove enrollment or donate source permission.
   Repeat provisioning/schema application without reopening protected grants.
   Keep retention disabled; maintenance is not permission to reclaim content yet.

The grant patch alone does not provide normalized application writes or fence
an old reader with shared owner credentials. It is not a standalone deployment
approval. Keep first-format-2 cutover blocked until all three remaining proofs
are recorded against the actual candidate configuration. Preserve this partial
receipt and original logs rather than relabelling it a completed ST14.

## Closing preservation checks

The two tested SQL/test source hashes match the final checkout in
`source-verification.json`; Python parsing and `git diff --check` pass.
Only the task-created PostgreSQL container was stopped, after the bounded
runners exited; its data directory, rows, logs and source copy are retained.
`service-verification.json` reports `services_unchanged: true`, with no existing
container identity, PID, running/stopped state or restart-counter changes and no
new unrelated containers. Before/after inventories are retained. The live API
inspection performed only a read-only role-metadata query. No live permission
or service change, source migration, model work or dependency installation ran.
