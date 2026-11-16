# B3 isolated storage qualification

This local candidate implements only S3 fixture upload/read and machine credential
scope qualification. It has no browser interface, user login, upload capability
gateway, immutable object policy, deletion lifecycle, or production deployment.
B3.2 single-request interruption and B3.3 independent logical restore are
qualified below for this exact local fixture profile.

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

These B3.1 checks prove two namespace paths and tested access separation. They do not prove
private deduplication, independent erasure, process/host interruption recovery, backups,
encryption at rest, HTTPS, account-level authorization or application CUDA.
The live named volumes alone are not an independent backup.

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

## B3.3 independent encrypted logical restore

`backup.py` exports a bounded logical checkpoint through authenticated S3 reads;
it never copies a live LevelDB directory. The accepted source had three buckets,
18 objects and 188625 logical bytes, including the 131072-byte independent B3.2
probe and the empty owner-B bucket. Counts are discovered from complete listings,
not fixed at the original two B3.1 objects. Two complete exports, conditional GETs,
final HEAD passes and before/after read-only native metadata observations must
agree. The source fixture had no active application writer; this is a stable
quiescent-fixture observation, not an atomic snapshot protocol for concurrent
production writers.

The encrypted checkpoint includes all object bytes, keys, scope, SHA-256, original
ETag/timestamp provenance, supported HTTP headers, bucket configuration, all native
bucket/object metadata, the sealed account registry and three scoped credentials,
the revoked original bootstrap credential for denial tests, and exact hashed
Compose/configuration/client files. Object bodies are keyed by digest inside JSON;
object keys never become host filenames or unvalidated native shell commands.
The current profile requires private bootstrap-owned buckets/objects with one
bootstrap `FULL_CONTROL` object grant, no custom native tags/encryption/retention,
empty location, disabled versioning, no pending multipart uploads and no bucket
policy/lifecycle/CORS configuration. Unsupported profiles fail before backup or
restore rather than silently dropping those fields.

Bounds are 1000 objects, 8 MiB per object, 16 MiB total logical bytes and 32 MiB
encoded input. This fixture tool accepts ASCII key components containing letters,
digits, `_`, `.`, `-` and `/`, with no empty, `.` or `..` components. Restorable
headers are content type/encoding/disposition/language, cache control, expiry and
`x-amz-meta-[a-z0-9-]+`, with at most 32 headers and 8192 printable ASCII characters
per value. Profiles outside those limits need a separately qualified procedure.

The existing host OpenSSL encrypts the in-memory JSON with AES-256-CBC and
PBKDF2-SHA256 at 200000 iterations, using a random private passphrase file.
An independent random HMAC-SHA256 key authenticates the versioned envelope and
ciphertext before decryption. Every runtime-file and body hash plus the entire
manifest is validated before creating destination resources. Artifact and key
directories must be separate, mode 0700, with mode 0600 files; there is no retained
plaintext body archive. Credentials are never included in console receipts.
The artifact lives outside Docker volumes on this Mac. It is independent of those
volumes, but the same physical machine remains a shared failure domain: this does
not qualify offsite backup, machine-loss recovery or separately administered keys.

Example commands run from repository root; use fresh absolute directories and a
fresh project name for every restore. `inspect` authenticates and validates without
contacting either storage deployment.

```sh
python3 -B rebuild/storage/backup.py capture \
  --source-env /Users/bruno/.config/dentro-b31-storage-20261116/runtime.env \
  --artifact-dir /PRIVATE/backup --key-dir /SEPARATE/keys
python3 -B rebuild/storage/backup.py inspect \
  --artifact-dir /PRIVATE/backup --key-dir /SEPARATE/keys
python3 -B rebuild/storage/backup.py restore \
  --artifact-dir /PRIVATE/backup --key-dir /SEPARATE/keys \
  --target-dir /PRIVATE/fresh-runtime --project dentro-rebuild-b33-fresh
python3 -B -m unittest discover -s rebuild/storage -p 'test_*.py' -v
```

Restore reads bodies, metadata and credentials only from that authenticated
artifact. It refuses an existing target directory/project, labelled resources,
colliding unlabelled resource names or a nonempty target inventory. Before any
bucket/body write it checks rendered routes/mounts/image pins, prohibits external
resources and driver redirection, then inspects the running target's fresh volume
names, network IDs, internal routes, mounts and actual image ID. The target uses
the same pinned 4.54 image and a distinct project, body/metadata volumes and two
internal networks. Its client receives only restored target files and the target
client network; no source volumes or source gateway/network are available.

A new temporary bootstrap identity creates the three fresh buckets under the
original `bootstrap` creator ID. The driver replaces its server configuration with
the exact restored sealed JSON data and restarts only the new S3 service before
restoring bodies with the original scoped credentials. JSON whitespace is
normalized; account IDs, credentials and grants are unchanged. The restored
native owner/ACL, logical size/type, UID/GID and file mode must equal the artifact.
Native timestamps, inode/chunk IDs and write IDs are regenerated. Original
Last-Modified values remain provenance inside the checkpoint, not restored S3
Last-Modified values. This is a logical object/ownership restore, not a physical
SeaweedFS volume or LevelDB restore.

Cold-start qualification exposed a real readiness race: HTTP availability alone
did not mean S3 had received its distributed lock ring. A timed-out first PUT
eventually committed one 81-byte object, so the driver preserved that partial
target and stopped its S3 service; it never retried the ambiguous write. The
corrected driver waits at most 45 seconds for the latest nonempty lock-ring event
from the **current S3 start**, then probes the target master's leader-aware
`/readyz` for HTTP 200. It checks this before bootstrap and again after sealing and
restarting S3. The successful developer restore observed 11 initial polls and two
post-seal polls. The pinned S3 `/readyz` only reports HTTP liveness and is not used
as proof that coordinated writes are ready.

Preserved test networks exhausted this workstation's default Docker address pool.
An optional paired `--control-subnet CIDR --client-subnet CIDR` adds explicit IPAM
only to the fresh target networks. Each must be a distinct RFC1918 IPv4 `/24`,
without overlap with any existing Docker subnet or IPv4 host route; rendered and
running network configuration must match that exact pair. The independent final
run used `10.253.0.0/24` and `10.253.1.0/24` after those live checks. This changes no
Docker daemon setting or existing network and does not remove preserved networks.

Each successful fresh restore verifies every exact downloaded body and SHA-256,
HEAD metadata, all three complete scoped listings and native logical metadata.
For every object, cross-scope, anonymous, unknown-key, wrong-secret and both
revoked bootstrap identities must receive GET/HEAD 403; the same identities must
also receive bucket LIST 403. Owner B still lists exactly its own empty bucket.
The retained 18-object inventory yields 273 such denials. DNS and direct-IP native
interface probes plus actual Docker attachment inspection qualify client isolation.
All checks are diagnostics, with no browser interface, application authorization
gateway, database `ready` flag or publication action.

`restore-receipt.json` is written mode 0600 inside the new runtime directory only
after all checks pass; it records counts, hashes and measured runtime isolation.
If a launched restore fails, the driver stops only that new candidate S3 service,
preserves its backend/volumes and writes `restore-failure.json` for the operator.
It does not retry mutations, erase failure evidence or reuse a partial target.
No application traffic is opened by either outcome.

The final encrypted artifact is
`/Users/bruno/.local/share/dentro-b33-backup-20261116-final`; its separately stored
key directory is `/Users/bruno/.config/dentro-b33-backup-key-20261116-final`.
The developer restored that artifact into `dentro-rebuild-b33-ready20261116` and
the independent reviewer restored it into `dentro-rebuild-b33-reviewpass20261116`.
Both normal runs verified all 18 objects, 188625 bytes, 273 denied reads/listings
and 21 native logical metadata records. The developer receipt is
`/tmp/dentro-b33-ready-restore.json`; the verification receipt records the
independent evidence paths and retained service states.
Earlier B3.3 target services were stopped after verification without deleting
their volumes, objects, runtime files or evidence. Existing B3.1 and unrelated
containers were not restarted or reconfigured.

The strongest alternative was a physical body/metadata snapshot. A live LevelDB
copy would not establish consistency, and stopping the source was outside this
qualification. The logical checkpoint proves recovery of the measured fixture's
bytes, ownership and supported metadata while keeping those physical-restore,
concurrent-writer, cross-host and production recovery limits explicit.
