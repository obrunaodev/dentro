# B3.3 isolated storage restore · 2026-11-16

**Accepted in isolation.** Sol 6.1 Ultra implemented the recovery tooling and a separate Sol 6.1 Ultra independently restored and reviewed it, following the user's model change. The original 45-minute window began at 17:43 UTC; all acceptance work finished within that window. No original service was stopped, restarted or reconfigured.

## Checkpoint and restored inventory

The source is the retained B3.1/B3.2 isolated SeaweedFS profile, not legacy Dentro or Cisca storage. Its complete inventory contains **18 objects, totaling 188625 logical bytes**, across three bucket scopes: one shared fixture, seventeen owner-A fixtures and an empty owner-B bucket. This includes every retained B3.2 diagnostic object, including the independent 128 KiB probe. Nothing was selected solely because its name matched an expected fixture.

The [backup CLI](../../../rebuild/storage/backup.py) exports all objects and supported metadata through authenticated, conditional S3 reads. It compares complete inventories and object headers before and after capture. A read-only native metadata export supplements S3 because scoped credentials cannot inspect every ACL/owner field. All 21 native entries—three buckets and eighteen objects—were captured and checked for supported ownership, ACL and filesystem attributes. No live LevelDB files were copied.

The checkpoint contains bodies, bucket/object metadata, the sealed account/access configuration, scoped credentials, revoked bootstrap audit credentials and six pinned runtime files. It validates every body hash, object scope, header and supported metadata profile before creating a restore target. Unsupported policies, active multipart uploads, versioning, retention/remote-storage features, unsafe names and nondefault unsupported metadata fail closed.

OpenSSL encrypts the checkpoint with AES-256-CBC and PBKDF2-SHA256 at 200000 iterations. A separate random key authenticates the header and ciphertext with HMAC-SHA256, checked before decryption. Artifact/key directories are separate and mode 0700; files are mode 0600. No SDK or package was installed.

| Final artifact | Location or identity |
|---|---|
| Encrypted checkpoint | `/Users/bruno/.local/share/dentro-b33-backup-20261116-final/checkpoint.enc` |
| Authentication envelope and capture receipt | Same directory, `envelope.json` and `receipt.json` |
| Separate key directory | `/Users/bruno/.config/dentro-b33-backup-key-20261116-final` |
| Ciphertext SHA-256 | `0537bafba451594fa66f4537798ea64c95a731868388d0e850617c9f6c37d406` |

These files are independent of Docker's source volumes, but remain on the same physical workstation. They do not provide off-site durability or protect against loss of that workstation. The restore uses the cached pinned SeaweedFS and diagnostic-client images; image recovery on a blank host is not qualified here.

## Clean targets and access verification

The normal restore command authenticates/decrypts the artifact and validates the entire manifest before provisioning. It refuses an existing project, preexisting resource names and nonempty storage. New projects receive fresh internal networks and volumes. Rendered Compose and actual Docker inspections verify the exact image, mounts, volume names, networks and absence of published ports before bootstrap or object writes. Restore clients mount only their new runtime/credentials and join only their target client network; no source volume, configuration mount or source route supplies missing data.

Temporary target-only bootstrap credentials create the three buckets. The exact sealed source account/access configuration then replaces that login before restoring object bodies. The creator account record persists without reactivating either the old source bootstrap key or the temporary target key. All ordinary identity grants remain scoped to their own bucket.

| Successful final run | Project | Evidence |
|---|---|---|
| Developer, including cold-write readiness | `dentro-rebuild-b33-ready20261116` | `/tmp/dentro-b33-ready-restore.json` |
| Independent normal entrypoint | `dentro-rebuild-b33-reviewpass20261116` | `/tmp/dentro-b33-review-20261116/final-pass-restore-command.json` |

Both recovered all 18 objects from the encrypted artifact alone. Exact downloaded bytes and SHA-256, object sizes, ETags, supported HTTP/user metadata, complete scope listings and bucket configurations matched. Native owner, ACL, mode, UID/GID, MIME and TTL semantics matched across all 21 entries. Source timestamps remain in the checkpoint for provenance; new storage timestamps, chunk identifiers and internal write IDs are deliberately regenerated, so this is a logical restore rather than a byte-for-byte physical snapshot.

Each normal verification completed **273 HTTP 403 checks** covering unauthorized GET/HEAD/LIST requests, including cross-owner, anonymous, unknown-key, wrong-secret and both revoked-bootstrap cases. Positive scoped listings preserved the 1/17/0 object counts. The independent reviewer additionally sent **54 identical-body PUT/public-ACL probes** against the restored objects; all returned 403. All eighteen hashes, headers and Last-Modified values, and all twenty-one raw native metadata records, remained unchanged afterward.

Independent network tests proved native control ports reachable from the target control network but unreachable from its client network. The client also could not reach source-native ports or the source S3 endpoint. Actual ephemeral-client Docker inspection confirmed only target networks and target read-only configuration mounts.

## Issues found and corrected

1. **Malformed metadata headers.** A header name containing a line break passed manifest validation and would fail at HTTP upload. Header names, values and limits now fail before target writes; regression tests cover this boundary.
2. **Cold write readiness.** An S3 authentication response did not establish write readiness. Two new candidates stored one complete 81-byte object before the restore client failed. Initial logs showed zero filers, delayed lock-ring registration and missing-lock-server errors; these observations and the corrected fresh passes support a cold-readiness diagnosis. The first wrapper discarded client stderr, so its exact HTTP status or exception is unavailable and is not reconstructed here. Gateways were stopped, data preserved, and no completion receipt was issued. Reusing a failed project was independently rejected. The corrected runner waits for the current gateway process's nonempty lock-ring registration and the actual target master's ready response before bootstrap, and again after sealing credentials. The final independent run observed eleven bounded startup polls and two after restart, with master readiness HTTP 200. There is no fixed startup delay or retry of an ambiguous PUT. New failures retain private stderr evidence; HTTP 500 is exercised by a separate local regression fixture, not claimed as the original error.
3. **Address-pool exhaustion.** Preserved qualification networks exhausted Docker's automatic subnet pool. Optional caller-supplied control/client IPv4 subnet pairs are now checked against all Docker IPAM allocations and actual host routes, then enforced in rendered and running topology. The independent target used fresh internal `10.253.0.0/24` and `10.253.1.0/24` networks. Existing networks and daemon settings were preserved. These subnets now belong to that retained target and must not be reused for another project.
4. **Compose override isolation.** The first subnet override lost `internal:true` during Compose merging. The pre-start gate rejected it before resource creation. Generated overrides now explicitly preserve internal networking. Regression tests check generated overrides and topology rules at the Docker I/O boundary; the normal restore separately exercised actual Compose preflight and fresh startup.

Any failure after target startup stops only that new gateway and records private failure evidence. It never issues a success receipt, silently retries an ambiguous write or merges into a partially restored target. Earlier successful, failed and preflight-only candidates remain preserved for inspection; no objects, containers, volumes or networks were deleted. Only this task's temporary test services were stopped to release resources. All nine reviewer-created containers, including the final successful reviewer target, are exited; all six named reviewer volumes remain present. The successful developer `ready20261116` backend and S3 gateway remain running.

## Independent evidence and original-state preservation

Parent authenticated/decrypted the final artifact independently and reconciled all eighteen entries against its pre-task source hashes, sizes, ETags, Content-Type and Last-Modified. A final read-only S3/native check found every source object and all 21 raw native entries unchanged. All **52 pre-existing container IDs, states, start times and restart counts** remained unchanged. The existing catalog health endpoint still returned PostgreSQL ready and its catalog remained correctly empty after B2.3.

Evidence locations:

- `/tmp/dentro-b33-baseline-20261116/` — original container and all-object baseline.
- `/tmp/dentro-b33-parent-verification.json` — authenticated artifact/source preservation checks.
- `/tmp/dentro-b33-review-20261116/` — independent restore, topology, failure-path, negative-write and final reconciliation evidence.
- `/tmp/dentro-b33-developer-retained-states.json` — retained developer target states.

Parent reran the complete storage regression suite:

```text
Ran 25 tests in 3.658s
OK
```

The tests cover corrupt bodies and authenticated envelopes, unsafe scope/key/header metadata, backup/key separation, resource reuse, subnet overlap, generated overrides and rendered-topology rules, cold readiness, failed-write non-retry and gateway quarantine, alongside B3.1/B3.2 regressions. Docker/netstat I/O is simulated in those focused topology tests; actual Compose and runtime isolation are proved by the fresh restores. The independent reviewer additionally exercised malformed and tampered artifacts offline, before provisioning.

The four-file reviewed manifest SHA-256 is `e5d6bab4af264d454e1a7f985f6e8979c0dd9be1b549286ac6fc046e72e46511`, covering `README.md`, `backup.py`, `recovery.py` and `test_recovery.py` under `rebuild/storage/`. Sort full repository-relative paths and hash UTF-8 lines `<file SHA-256>  <path>\n`. [Storage instructions](../../../rebuild/storage/README.md) document capture, inspection, clean-target restore, supported bounds and operator configuration.

The strongest alternative was a physical storage snapshot. A direct copy of live LevelDB files would not prove consistency; stopping the source was outside this task. The logical checkpoint recovers the measured unversioned private fixture profile while preserving source availability. This is not an atomic backup under concurrent writers, a general physical/large-corpus restore, an off-host backup strategy, or an application/database recovery rehearsal. Those remain later release gates.

**B3.3 and Phase B are complete in isolation.** No production cutover, real-user upload interface, cross-host deployment or production backup policy is approved by this receipt.
