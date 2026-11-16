# B3.1 isolated storage foundation

This local candidate implements only S3 fixture upload/read and machine credential
scope qualification. It has no browser interface, user login, upload capability
gateway, immutable object policy, deletion lifecycle, or production deployment.
B3.2 single-request interruption is qualified below; B3.3 independent restore
remains untested here.

## Exact build

The official [4.54 release](https://github.com/seaweedfs/seaweedfs/releases/tag/4.54)
was the latest stable release when checked on 2026-11-16, published 05:31 UTC.
Compose pins `linux/arm64` and its platform manifest:
`sha256:6f6fc8c7586c6c8f97ed4f9ab4c5a19d11dd97beecf20486e02155bcef7f0fd2`.
The 4.54 multi-platform index was
`sha256:4b42c212543a0acd4c0e675215ecdcaf62a186ef98def76c7e12701871222d15`.
Docker Hub reported 271610384 compressed bytes; local image inspection measured
760534608 uncompressed bytes. Executing the pinned binary printed:

```text
version 30GB 4.54 5ef99c1d8 linux arm64
```

The diagnostic client uses the already-local Python API image by image ID with
`pull_policy: never`; its code uses only Python's standard library, with no added
SDK, host package, image build, or dependency download. This client pin is local
to the qualification workstation and is not a portable release artifact.

## Isolation and permissions

The backend joins only the internal control network. The S3 process bridges the
control network and a distinct internal client network. Diagnostic clients join
only the latter. No service publishes a host port. Native filer HTTP is also
disabled; master, filer gRPC, and volume interfaces remain trusted control-plane
interfaces, never user-facing APIs. Docker host administrators retain control.

Persistent named volumes separate body files from master/filer metadata. The
filer's explicit LevelDB directory is `/metadata/filer`. Each long-running
service runs as the external configuration's non-root UID/GID, drops capabilities,
has a read-only root filesystem and resource limits. A finite initializer alone
runs as root, with only CHOWN/DAC_OVERRIDE/FOWNER, to prepare new volume ownership.
Master growth is one volume per collection allocation and volume count is eight;
the 64 MiB setting is a rollover threshold, not a hard disk quota. This is a small
fixture profile, not a 1 GiB load or production capacity qualification.

Server configuration and independent client credential files are generated in a
new external 0700 directory, with files mode 0600. The server requires all three
machine identities; the diagnostic client harness deliberately mounts all three
to exercise them separately. There is no public-serving application here holding
private-user credentials. Neither mount is committed or printed in receipts.
The separate bootstrap admin file is mounted only for bucket creation; `seal`
removes that identity from the server configuration, and restarting S3 applies it.
The old bootstrap credential file stays external for audit and has no permission
after sealing. A top-level account registry retains the creator's ID/display name
without credentials or granted actions, so persistent bucket ownership resolves
after removing the temporary login identity. The pinned `iam.proto` account schema
and `auth_credentials.go` account loader support this separation. This profile
does not qualify bucket-owner administration or ownership migration.

Runtime grants are exactly Read/Write/List on one bucket per identity, with no
global action, anonymous identity, WriteAcp, embedded IAM, or automatic bucket
creation. Every bucket remains private at the S3 boundary. The word `public`
means the shared synthetic official-content scope, not anonymous S3 access.
Permission syntax and flags were checked against the pinned
[credential implementation](https://github.com/seaweedfs/seaweedfs/blob/4.54/weed/s3api/auth_credentials.go),
[S3 command](https://github.com/seaweedfs/seaweedfs/blob/4.54/weed/command/s3.go), and
[master configuration](https://github.com/seaweedfs/seaweedfs/blob/4.54/weed/command/scaffold/master.toml).

The alternative was the already-local MinIO server/client. It avoided a new
image pull but could not qualify the architecture's approved SeaweedFS build;
the pinned SeaweedFS binary and standard-library request signer were selected.

## Reproduce on this workstation

Use a fresh absolute external directory and replace `/PRIVATE` below with it.
Do not put credentials in the repository. Initializing an existing directory
fails rather than overwriting its credentials. All commands run at repository
root. Only the new `dentro-rebuild-b31` services are started/restarted.

```sh
python3 rebuild/storage/setup.py init /PRIVATE
docker compose --env-file /PRIVATE/runtime.env -f rebuild/storage/compose.yaml up -d backend s3
docker compose --env-file /PRIVATE/runtime.env -f rebuild/storage/compose.yaml run --rm -v /PRIVATE/bootstrap.json:/run/bootstrap.json:ro client bootstrap
python3 rebuild/storage/setup.py seal /PRIVATE
docker compose --env-file /PRIVATE/runtime.env -f rebuild/storage/compose.yaml restart s3
docker compose --env-file /PRIVATE/runtime.env -f rebuild/storage/compose.yaml run --rm client
python3 -m unittest discover -s rebuild/storage -p 'test_*.py' -v
```

The verifier writes only the two deterministic fixture objects; reruns overwrite
those same synthetic keys and never delete a bucket or other object. The three
empty buckets are bootstrap infrastructure; owner B intentionally has no uploaded
object. Identical fixture bytes exist independently at:

| Scope | Bucket | Key |
|---|---|---|
| Shared synthetic | `b31-official-synthetic` | `sha256/05be0ba0074e614ae362465d17428f1d5d6d261d8b7608166f5c2533748de40b` |
| Private owner A | `b31-private-owner-a` | `sha256/05be0ba0074e614ae362465d17428f1d5d6d261d8b7608166f5c2533748de40b` |

Each object is 81 bytes, checked by exact bytes and independently calculated
SHA-256 rather than S3 ETag. Existing-object GET/HEAD/PUT and bucket LIST must
return 403 for anonymous, public-scope, owner-B, unknown-key, and valid-key/wrong-
secret requests against owner A. Anonymous shared-scope GET/LIST and owner A's
attempt to attach a public ACL must also return 403. Responses must not contain
fixture content, listing entries, ETag, Last-Modified or custom digest metadata;
error XML may echo a caller-supplied resource path, which is not an undisclosed
object fact. Owner B's root listing must contain exactly its own bucket.
The final owner-A read confirms denied writes did not change the bytes.

This proves two namespace paths and tested access separation. It does not prove
private deduplication, independent erasure, process/host interruption recovery, backups,
encryption at rest, HTTPS, account-level authorization or application CUDA.
Bodies and metadata remain on this local host; they are not an independent backup.

## B3.2 interrupted single-request PUT qualification

Run the bounded drill against the retained profile without restarting services:

```sh
docker compose --env-file /Users/bruno/.config/dentro-b31-storage-20261116/runtime.env \
  -f rebuild/storage/compose.yaml run -T --rm --no-deps --entrypoint python client /work/interrupt.py
python3 -B -m unittest discover -s rebuild/storage -p 'test_*.py' -v
```

The drill uses only owner A's existing Read/Write/List permission and creates two
new keys under `b32/<random run UUID>/sha256/<expected full digest>/`. It never
rewrites the B3.1 keys or deletes objects. Each successful run retains two 4096-byte
complete synthetic objects for later inventory and restore qualification. Repeated
runs create additional pairs; B3.3 must enumerate them rather than assume only the
two original B3.1 objects exist.

A valid signed PUT declares the complete 4096-byte Content-Length and SHA-256,
then sends only 1024 bytes. Separate authenticated GET, HEAD and exact-prefix LIST
requests check visibility before the stream, while its socket remains open, and
three times after a write-side socket shutdown. The server's rejection response
is read, bounded and recorded; the observed pinned build returned
`499 ClientDisconnected`. The new key must remain GET/HEAD 404 with a NoSuchKey GET
error and no listing entry. A separate B3.2-owned key initially contains 46 complete
bytes; its bytes and size must remain unchanged throughout an interrupted
replacement. Each interrupted key then receives the identical full declared body,
using a signed Content-Length, and must return PUT/GET/HEAD 200, appear in LIST with
size 4096, and match exact downloaded bytes and SHA-256.

A full-length wrong-secret PUT returns `403 SignatureDoesNotMatch` without creating
the new key; this is a separate authorization control, never accepted as proof of
interruption handling. Anonymous, owner-B and wrong-secret reads of the completed
new object must also return 403. A full-length body changed after signing must
return `400 XAmzContentSHA256Mismatch` and leave the previous complete object intact.
The two original B3.1 objects are checked read-only before and after all mutations.

Here **ready** means actual complete-object accessibility through the authorized
S3 GET/HEAD/LIST namespace. No application database state, upload gateway, browser
interface, finalization capability or application `ready` flag exists in this
candidate. The JSON is evidence from real requests, not a publication control.
The tests exercise a real local HTTP server at the I/O boundary; the pinned
SeaweedFS drill remains the primary acceptance gate.

The strongest alternative was an application staging-and-promote layer. It is
unnecessary for this measured single-request PUT case: incomplete streams remain
invisible and previous objects survive. Application validation, quarantine,
immutable writes and owner-aware finalization remain later gates. This small
fixture does not qualify large uploads, multipart completion, process/host failure,
long-term orphan reclamation, or independent restore. No storage configuration,
runtime image, existing container state or shared GPU service is changed.
