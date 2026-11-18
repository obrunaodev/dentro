# D1 public document storage

This command-line, iaia-only module consumes actual route-bound C discovery
records. It has no browser interface, private upload path, extraction worker,
contest/act association, catalog publication or production deployment.

`cli.py` selects a bounded, explicitly named source/listing cohort from
`dentro_iaia_listing_edition_version`. Each promotion joins its material version
to a matching listing item, scan and `discovery_candidate` with an acquired
attachment. The attachment must have a matching committed page receipt backed
by an existing `institution_document` body or a verified content-addressed
object. The loader checks the source scan identity, route generation/policy,
redirect receipt, PDF header, acquisition time and exact SHA-256 of those
original bytes. Caller JSON, a candidate hash alone or a publication label cannot
approve a document.

The public S3 endpoint, bucket and public-only machine credential are explicit
operator configuration. The module reuses B3's SigV4 signer with its optional
authority argument; existing B3 callers retain the same default signatures.
No fixture bucket/endpoint global is changed or used as D1 configuration.
Every upload key is `sha256/<computed raw-file digest>`. Existing objects are
read and verified; mismatched content fails without an automatic overwrite.
After a new PUT, a full GET must match the expected bytes before PostgreSQL can
record the body. Each later `read_body()` checks the configured bucket and
rehashes the actual S3 GET; ETag or a stored timestamp is never a readiness test.

Object requests happen outside database locks. A second transaction reloads
and fences the same C observation before committing body/origin pointers.
Revocation or replacement during object I/O rejects the old promotion. A failed
PG transaction can leave an unreferenced complete object; retry verifies/reuses
it. No automatic object deletion or C-evidence cleanup occurs.

Iaia migrations 0035–0036 add only scalar metadata and foreign-key pointers:

- `public_document_body`: digest, configured bucket/key, byte count, media type
  and initial verification time.
- `public_document_origin`: immutable first accepted source URL/material version,
  final URL, digest, existing receipt scan/page, route generation and acquisition
  time. The original C body and observations remain intact.

An origin is historical audit evidence, not current authority. C deliberately
coalesces unchanged material and retains its first scan. `load_version()` instead
resolves the earliest matching observation in the **currently enrolled** route
generation. After a replacement/reacquisition it returns the new scan/generation.
The normal CLI selector excludes old material not reacquired in that generation,
so a replacement with changed bytes does not abort the batch on a historical row.
An existing first origin is reverified against its original retained receipt and
kept unchanged; C already owns later observations. Future D2 claims/results must
carry the newly resolved `Version.scan_id` and `Version.generation`, never treat
the first origin's generation as current authorization.

`resolve_metadata()` provides the same current observation, receipt and route
identity without selecting document bytes. Its immutable `VersionMetadata`
includes a binding digest and small attachment proofs, never `raw`. It shares
the canonical selector and receipt checks with `load_version()`. Frequent
authority fences can use this metadata path; it cannot establish byte integrity.
D1 promotion still loads and hashes the original bytes, and `read_body()` still
hashes the actual S3 response before extraction. Four PostgreSQL regressions
verify replacement, revocation, foreign receipts and the absence of raw-body
queries; the parent reran them with the 15 D1 tests (`Ran 19 tests in 4.610s`,
`OK`). Deliberately corrupting a test C body leaves its metadata identity intact
while full byte verification correctly rejects it.

## Local candidate commands

Use an explicitly provisioned isolated iaia PG16 and public S3 profile. The runner
creates a disposable, read-only client, attaches only those two named networks,
mounts only their application/public credentials and starts the pinned existing
Python runtime. It uses 256 MiB, one CPU, 80 processes and bounded temporary
storage; it stops/removes only that disposable client afterwards.

```sh
python3 rebuild/evidence/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/iaia/app_password \
  --storage-network dentro-autonomous-20261117-d1_clients \
  --storage-credential-file /tmp/dentro-autonomous-20261117-1050/storage/clients/public.json \
  --storage-endpoint http://s3:8333 --storage-bucket b31-official-synthetic -- \
  -m rebuild.evidence.cli \
  --source c-official-emater-54a51d2ef7e74f94b668b708d0a7f7fc --listing notice-to-files
```

Replace the final Python command with
`-m unittest rebuild.evidence.test_storage rebuild.evidence.test_runtime -v`
for actual S3/PostgreSQL qualification. Tests retain uniquely named synthetic
C/D fixtures and objects, and replay the existing frozen official EMATER capture
through normal C registration/discovery. They do not use an answer key as runtime
input.

The durable C bridge can stream up to 20 MiB for a dated link retained from its
exact parent publication page under an enrolled institution or attachment scope.
The live request must return the PDF directly. HTML and legacy responses keep
their 3 MiB limit, and other streamed source PDFs keep their 8 MiB limit.
Ordinary C invocations keep a 16 MiB byte budget. The reviewed stream may use up
to 24 MiB including preceding requests in the same invocation. D1 verifies one
object-backed attachment up to 20 MiB and keeps its 16 MiB multi-attachment
budget. Storage uses five-second socket timeouts and a ten-second operation
deadline. Native extraction has its own PDF size limit. Images, multipart
uploads, bucket-level object locking, automatic reclamation, host failure and
production capacity are outside this qualification. Concurrent legitimate PUTs
may write identical physical chunks; tests establish one logical S3 key/body and
two origins, not zero network retries or physical disk deduplication.

The strongest alternative was treating C's PG byte rows as the final document
archive. It was rejected because it would not implement the approved object-store
authority or prove the real C-to-D handoff. Existing C evidence remains recoverable
until a separately approved cleanup and retention decision.
