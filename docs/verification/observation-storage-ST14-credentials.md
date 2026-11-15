# ST14 candidate credentials and obsolete-login fencing

The versioned credential split is implemented and verified on a dedicated PostgreSQL 16.14 instance on iaia. This is a synthetic candidate with a current schema and a small observation fixture. It does not qualify deployment on the full data copy. Production credentials and service configuration were outside this operation.

## Candidate identities

| Login | Consumer | Authority |
| --- | --- | --- |
| `dentro_candidate_runtime_v1` | API and qualified application workers via their existing `DATABASE_URL` | Application grants and the verified observation append function |
| `dentro_candidate_migration_v1` | Forward/reverse storage jobs via their own `DATABASE_URL` | Verified rebind and migration ledger grants |
| `dentro_candidate_validator_v1` | Page validator via `DENTRO_VALIDATOR_DATABASE_URL` in its Compose override | Validation grants |
| `dentro_candidate_maintenance_v1` | Dedicated maintenance process only | Must explicitly `SET ROLE dentro_candidate_owner_v1` to exercise ownership |

The database, application tables and schema belong to a role without login. The two restricted write functions retain their separate executor owner. The bootstrap superuser has a local peer-authenticated connection and no password. Neither the bootstrap socket nor the maintenance secret belongs in an application container. Grant provisioning and replacement of executor-owned functions remain bootstrap operations.

Give each process only its own credential. Supplying the new runtime password to an old binary would bypass the operational reader fence because qualified runtime users can read physical observation rows. The existing backup service names the old database account explicitly. Its configuration does not qualify it for any of the four new credentials. No shared Compose environment, image promotion, backup process or service rollout was changed.

## Reproduce on a dedicated logical-restore candidate

Use a PostgreSQL 16 cluster dedicated to a single database named `dentro_candidate_…`, listening on loopback. The legacy account must initially own the database and the restored application objects. The independent bootstrap account must connect through a local socket. Require SCRAM for TCP and peer authentication for local access. The old account may already be fenced after an interrupted attempt. The tool rejects foreign databases/ownership, prepared transactions, additional login identities, unsafe authentication rules, an unexpected cluster identifier, or a mode other than `inline_only`.

Prepare four independent, randomly generated URL-safe passwords of 32–128 characters in private files named after the logins above. Only the provisioner receives the private directory. It must own the directory and files; use modes 0700 and 0600. Set `DENTRO_CANDIDATE_ADMIN_DSN` to the local socket connection. Supply the system identifier from the candidate inventory, independently of the connection being checked.

```sh
python deploy/maintenance/storage_candidate_credentials.py \
  --database "$candidate_database" --system-identifier "$candidate_system_identifier" \
  --legacy-login "$candidate_legacy_login" --secret-dir "$candidate_secret_directory"
```

The first transaction disables the old login, removes its password and strips administrative attributes. The provisioner then drains that account’s existing sessions and repeats preflight. A second transaction transfers ownership, installs grants, creates all four service logins using SCRAM verifiers and audits effective permissions. If the audit fails, the ownership/login transaction rolls back and the obsolete credential stays fenced. Correct the reported cause on the isolated candidate and repeat the command. Re-running a successful installation refuses to replace issued credentials.

An alternative was to revoke the old login’s table grants. A superuser bypasses those grants, and a connection authenticated before the change can remain open. The regression holds an old transaction open to test both problems.

## PostgreSQL verification

The opt-in destructive-to-fixture setup requires an otherwise empty, dedicated test cluster. It creates synthetic roles and data. Run `test_storage_candidate_credentials` only with `ST14_EMPTY_PRIVATE_CLUSTER_SOCKET` directed at that fixture. Ordinary integration test discovery skips it. `ST14_PRIVATE_CANDIDATE_SECRETS` optionally supplies the private secret directory for a retained fixture.

The integrated test verifies:

- Wrong cluster identity and an unregistered login stop the operation before disabling the old account.
- A stale PUBLIC column grant blocks issuance, including through inherited permissions. No new owner survives the aborted transaction. The old session disconnects, its unfinished insert rolls back, and the old password fails on reconnect.
- Retrying after removing the conflicting grant succeeds. All four accounts authenticate over TCP using independent passwords. The legacy password and all twelve cross-account password combinations fail.
- Effective memberships, role attributes, schema/table ownership, definer signatures and search paths match the intended split. Direct observation insert/update fails for runtime, migration and validation, including after replaying provisioning with the runtime function grant temporarily removed.
- The three application consumers open the current repository without schema-owner rights. The verified runtime append succeeds. The original observation ID, parent and payload remain intact. Maintenance can access owner data after explicit elevation.

Four additional process probes ran separately from the provisioning container. Each received one read-only secret, no bootstrap socket, no Linux capabilities and no GPU. All four connected with their intended identity. The database remained in `inline_only` at revision zero.

Retained candidate on iaia: container `dentro-st14-creds-db-handoff`, database `dentro_candidate_st14`, system identifier `7708494825786322985`. Its Docker data volume and private handoff directory `/home/iaia/dentro-st14-creds-20261115T2001` were preserved. The private handoff credentials are in the root-only handoff-secrets subdirectory. The candidate was stopped cleanly with exit code 0. This private fixture has no published port. The four probe containers and `dentro-st14-creds-check-handoff` retain their output. No password appears in this report.

The integrated cutover reported `Ran 1 test in 2.475s`, `OK`. The existing role-boundary and restricted-writer suites reported `Ran 21 tests in 104.119s`, `OK` in a separate isolated database. All four service-process probes passed on the retained candidate. Hashes of the two provisioning SQL files, the provisioner and the new regression matched the tested files on iaia.

ST14 still requires the separate concurrent authority and corrupt-content qualification. This credential proof does not authorize first-format-2 activation, retention, or distributing a new service password to an unqualified consumer.
