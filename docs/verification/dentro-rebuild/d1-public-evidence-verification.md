# D1 public evidence candidate verification · 2026-11-17

Implemented the iaia-only C-to-D storage bridge in `rebuild/evidence`, with
append-only iaia migrations 0035–0036. This receipt records local candidate
evidence; independent acceptance and the delivery ledger remain parent-owned.
No D2 lease/extraction code, E act/contest decision, private upload path or browser
interface is included.

The [author output](d1-public-evidence-tests.txt) returned
`Ran 15 tests in 4.101s`, followed by `OK`: one operator-configuration test plus
14 actual S3/PG16 tests. The parent independently ran the earlier 13-case runtime
tests and recorded `Ran 13 tests in 6.365s`, followed by `OK`, in
`/tmp/dentro-autonomous-audit-20261117-1050/d1-parent-tests.log`.
The B3 storage unit suite, including the compatible signing-authority addition,
returned `Ran 6 tests in 0.008s`, followed by `OK`.

Tests used only the newly isolated `autonomous20261117` iaia PG16 instance and
the parent-provisioned `dentro-autonomous-20261117-d1` SeaweedFS profile. The
client mounted only the iaia application credential and public-bucket credential,
joined only their explicit internal networks, and used the existing pinned
Python runtime. No package, SDK, image pull, old storage, GPU or production
service change was needed. The retained SeaweedFS build is the approved B3 pin;
the endpoint and bucket are explicit operator arguments, not runtime fixture
constants.

The bridge reads a material `listing_edition_version`, its matching currently
authorized listing item/scan, acquired `discovery_candidate`, committed source
receipt and original C byte row. It recomputes the raw-file hash before storage.
S3 PUT success alone cannot commit a pointer: a complete GET must match the bytes,
then a second route fence and source revalidation precede the atomic metadata
transaction. New PG tables contain scalar body metadata and immutable references,
not copied PDF/HTML/JSON payloads. Original C bytes remain unchanged.

Sequential and concurrent mirror drills prove two source origins and one body
row; authenticated S3 prefix LIST also reports one logical key with the expected
size. Changed bytes at the same URL retain two material versions and both exact
bodies. Replay adds zero body/origin rows. Signed partial PUT through the actual
promotion I/O boundary leaves no accessible object or committed pointer; a full
retry succeeds. A real PG failure after inserting an origin rolls the whole
metadata transaction back, while a retry verifies/reuses the complete S3 object.
Every reader rehashes actual S3 bytes and rejects external corruption without an
automatic overwrite. Candidate hash manipulation without the corresponding C
receipt is rejected before storage.

Review found C's first-scan pointer could remain at generation 1 after unchanged
generation-2 reacquisition. The corrected loader resolves the earliest matching
observation in the current generation. Actual C recover/reacquire tests cover
first promotion after replacement and replacement after an earlier promotion.
An existing first origin is reverified against its historical receipt and kept
byte-identical; current authority comes from the new `Version.scan_id` and
`Version.generation`. A generation-1 promotion already in flight is rejected even
when generation 2 has reacquired identical bytes. D2 must use this current Version,
never the historical first origin, for eligibility and result fencing.
Review also combined route replacement with changed bytes at the same URL.
The normal CLI cohort now excludes material without an acquired observation in
the current generation. A real CLI subprocess succeeds on two consecutive runs
after that combination, selecting the new material while preserving both bodies
and the immutable old origin. Historical versions remain stored and old work is
still denied by the canonical loader.

The [normal retained EMATER replay](d1-official-emater-replay.json) consumes
`c-official-emater-54a51d2ef7e74f94b668b708d0a7f7fc` / `notice-to-files` directly.
Its one acquired PDF is 87512 bytes with SHA-256
`3fcd7803952788bec8607c7408419e31f45abe7d1e2e1ad59953b55a37b905f6`.
The first invocation created one body and one origin; the saved repeat reports
one promoted version and zero new bodies/origins. The integration suite also
replays the frozen official EMATER capture through normal C discovery; two
oversized files and unresolved history remain visible C gaps, not D successes.
The [module README](../../../rebuild/evidence/README.md) contains the exact runner,
configuration and bridge command.

This establishes application-enforced content addressing, not bucket-level
object locking, zero physical append garbage, or physical disk deduplication.
Concurrent identical PUTs and network retries may create physical chunks before
SeaweedFS compaction. Larger C responses, multipart uploads, private scopes,
automatic deletion/cleanup, backup changes and production capacity remain outside
this gate. `git diff --check` returned no errors.
