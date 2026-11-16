# B3.1 pinned storage and authorized fixture uploads · 2026-11-16

**Accepted as an isolated local storage foundation.** Sol Low implemented the candidate; Sol High independently verified the normal S3 requests, access boundaries and exact build. The active work started at 16:33 UTC and finished within the 45-minute cap. No actual iaia or VPS deployment occurred, and no browser upload interface was added.

## Build and isolated runtime

The [SeaweedFS 4.54 release](https://github.com/seaweedfs/seaweedfs/releases/tag/4.54) is pinned to the `linux/arm64` manifest `sha256:6f6fc8c7586c6c8f97ed4f9ab4c5a19d11dd97beecf20486e02155bcef7f0fd2`. The multi-platform release index is recorded in the [storage instructions](../../../rebuild/storage/README.md); other architectures were not executed in this card.

Actual local image inspection returned image ID `sha256:73abc42ba2cf6238e6e1370c57c3a3518dc2ab4d1ba5e6ea5c5af87ae5545fd6`, architecture `arm64` and size `760534608` bytes. The registry's compressed layers total `271610384` bytes. Running the pinned binary returned:

```text
version 30GB 4.54 5ef99c1d8 linux arm64
```

The new Compose project is `dentro-rebuild-b31`. Its backend joins only an internal control network. A separate S3 gateway joins control and client networks; diagnostic clients join only the client network. No host ports are published. Native filer HTTP is disabled. Both long-running services run as UID/GID `501:20`, with read-only root filesystems, dropped capabilities, 0.5 CPU and 512 MiB limits each. The completed volume initializer alone runs as root, with only CHOWN/DAC_OVERRIDE/FOWNER and no network.

Two new named volumes preserve object bodies and master/filer metadata separately. Filer metadata uses SeaweedFS's internal LevelDB directory; no application database or PostgreSQL schema was changed. The 64 MiB volume setting is a rollover threshold, not a disk quota. A point-in-time idle observation measured approximately 126 MiB backend memory and 28 MiB gateway memory; this is not a load or VPS capacity qualification.

The diagnostic client reuses the existing Python runtime image and standard library. No SDK, host package or extra dependency was installed. The new SeaweedFS image pull was required by the requested build qualification. Credentials live outside the repository under `/Users/bruno/.config/dentro-b31-storage-20261116`, with a mode-0700 directory and mode-0600 files. No credential values or signed headers are included in this report.

## Upload and access evidence

Two independent bucket/key paths store identical synthetic bytes:

| Scope | Bucket | Result |
|---|---|---|
| Shared official-content fixture | `b31-official-synthetic` | PUT 200, GET 200, exact bytes/hash |
| Private owner-A fixture | `b31-private-owner-a` | PUT 200, GET 200, exact bytes/hash |

Each object is 81 bytes, with SHA-256 `05be0ba0074e614ae362465d17428f1d5d6d261d8b7608166f5c2533748de40b`. Its key is `sha256/<that digest>`. The third bucket is scoped to the owner-B test identity and intentionally contains no uploaded fixture. Its recorded creator account remains `bootstrap`; access grants and creator metadata have separate purposes. The word shared does not grant anonymous S3 access.

The normal verifier uses authenticated S3 PUT/GET over real HTTP. It compares actual downloaded bytes and SHA-256, independently of S3 ETag. Repeated verifier runs overwrite only the same two synthetic keys; they do not create new logical objects. This is not an enforced immutable-write policy or a proof of physical deduplication.

All 23 negative HTTP checks returned 403: anonymous, shared-scope, owner-B, unknown access key and valid-key/wrong-secret attempts against the existing private object and its metadata/listing, anonymous shared-object/listing requests, and an owner-A attempt to make the object public by ACL. Responses exposed neither fixture bytes nor object headers/listing entries. Owner B's root bucket listing contained exactly its own bucket. A final authorized read confirmed that denied writes had not changed the private bytes.

Sol High separately proved that native backend ports 9333, 8080 and 18888 were reachable from the control network. The same direct-IP probes timed out from the client network; backend DNS was also unavailable there. Thus access denial was not merely the result of testing nonexistent storage services. The Docker host and gateway remain trusted infrastructure.

Runtime identities have exact per-bucket Read/Write/List grants, with no global action, anonymous identity or WriteAcp grant. IAM and automatic bucket creation are disabled. The diagnostic harness deliberately holds all three synthetic scoped credentials to test them independently; it is not an application service or a demonstration of account-level upload authorization.

## Corrections verified during the card

The first allocation profile allowed four volumes while the default growth rule requested seven. A private upload returned HTTP 500. The candidate now explicitly grows one volume per single-copy collection allocation and permits eight volumes, preserving those already created. Real uploads on both scopes and a configuration regression test passed after the correction.

Revoking the bootstrap login initially left its bucket creator unresolved. The final configuration retains a credential-free creator account record while removing the privileged identity. This follows the pinned [account schema](https://github.com/seaweedfs/seaweedfs/blob/4.54/weed/pb/iam.proto) and [bucket-owner lookup](https://github.com/seaweedfs/seaweedfs/blob/4.54/weed/s3api/bucket_metadata.go). The reviewer verified an existing private-object request signed with the old bootstrap credential returned `403 InvalidAccessKeyId`. Fresh logs contained zero invalid-owner warnings after final reads. No fallback owner behavior is required by the accepted configuration.

Only the newly created candidate services were restarted to apply these configuration corrections. All 49 pre-existing containers retained their original IDs, states, start times and restart counts, compared against `/tmp/dentro-b31-baseline-20261116/containers.json`. The existing catalog still returns HTTP 200 with zero current entries, as expected after B2.3. Original data, volumes, images and unrelated drafts were not removed or rewritten. Raw server logs can contain attempted access-key identifiers and remain restricted diagnostic evidence; they are not copied into this report.

## Reproduction and independent results

Follow the [storage README](../../../rebuild/storage/README.md) to provision a fresh isolated profile. For the retained candidate, this non-destructive fixture rerun is sufficient:

```sh
docker compose --env-file /Users/bruno/.config/dentro-b31-storage-20261116/runtime.env \
  -f rebuild/storage/compose.yaml run -T --rm --no-deps client
python3 -B -m unittest discover -s rebuild/storage -p 'test_*.py' -v
```

Parent independently ran both commands after the final account-registry correction. Actual outputs included:

```text
PASS: 2 authorized uploads and reads
PASS: 23 HTTP 403 access denials; owner listing and backend DNS checks passed
Ran 5 tests in 0.006s
OK
PASS: all 49 original container identities, states, start times and restart counts preserved.
```

Parent evidence is `/tmp/dentro-b31-parent-verification.json`; the developer's normal runtime receipt is `/tmp/dentro-b31-storage-verify.json`. The live file hashes at `/tmp/dentro-b31-storage-live-file-hashes.txt` demonstrate observed files only. They are not a backup or a consistent restore checkpoint. Sol High independently reran all five regression tests and the normal verifier, and approved B3.1 with no blocking findings.

The eight-file reviewed manifest SHA-256 is `fbc1721c62058623cccb626d8c8e74f52fe33872b4add21f6c26a67e130404ef`. It covers all eight files directly under `rebuild/storage/`: sort full repository-relative paths and hash UTF-8 lines `<file SHA-256>  <path>\n`.

The strongest simpler alternative was a single all-in-one storage process on the client network. That would expose native storage interfaces alongside S3 and permit bypass of S3 access checks. The separate gateway and control network preserve the intended boundary. Reusing local MinIO instead would not qualify the approved SeaweedFS build.

B3.1 is complete locally. B3.2 interrupted-transfer handling and B3.3 independent restore remain open. Application upload capabilities, user-session authorization, immutable writes, retention/deletion policy, cross-host TLS and production capacity retain their later acceptance gates. Phase B is not yet complete.
