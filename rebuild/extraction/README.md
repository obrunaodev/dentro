# D2 leased native page evidence

This iaia-only command-line module schedules public PDFs already verified by D1.
It has no browser interface, automatic background service, private source path,
fact/catalog approval, OCR/layout orchestration or production deployment.

Enrollment resolves the current C material/scan/route metadata, reads and hashes
actual D1 S3 bytes, and uses the cached CPU Poppler metadata adapter to obtain
page count and tool version. A second source fence creates one immutable run and
bounded page intents. Queue rows contain identities/configuration and checkpoints,
never PDF bytes or copies of page candidates.

`claim_page()` rotates an opaque token using PostgreSQL time. Source/policy
authority is checked before a claim and again at commit. Each page permits three
automatic committed claims. An additional global execution lease coalesces
in-flight work by document digest/page/full-page region/method/configuration,
independent of source origin, account and decision policy. A busy global page
does not consume an intent attempt and does not block other available pages.
Global attempts are also capped at three across aliases; lifetime attempts and
operator retry history survive explicit retry grants.

SQL locks are released before S3/native work. Candidate shape/geometry/encoding
validation and canonical hashing happen outside transaction locks. Commit then
rechecks immutable run context, current source/policy, page token and expiry,
and the canonical global execution token before atomically storing the immutable
candidate, policy decision and checkpoint. Expiry is checked again after writes.
A global-lease bypass is allowed only when the canonical candidate ID already
exists for the recomputed cache key; incoming execution flags never authorize it.

Candidates are shared once by extraction identity. Decisions are separately
keyed by candidate and policy revision. A new operator policy revision can
revalidate existing candidates without Poppler. Policy/source changes fence old
work. `native_evidence` accepts bounded literal words and their PDF-point boxes;
reading order remains `tool_order_only`, and `fact_approval` is always false.
Empty or suspect output remains unresolved with a later repair step. Ordinary
native failures record a bounded reason/source intent and release their lease,
so other pages continue. A process crash leaves only an expiring lease; resume
skips already committed pages.

Reads perform no extraction. `assemble()` returns ordered checkpoint/decision
metadata with `after_page`, default 20 and maximum 100, plus SQL aggregate status.
It never fetches whole-document candidate JSON. `read_words()` returns one page's
word chunk, default 200 and maximum 1000. Both recheck current source metadata
and policy. The shared D1 metadata resolver fetches no C raw PDF; a native worker
still rehashes the actual S3 body before producing new evidence.

## Local candidate verification

Iaia migrations 0037–0043 add policy revisions, immutable candidate/decision
cache, source-bound runs, page checkpoints and global execution leases.
The runner uses only the existing cached CPU image
`sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`
(`linux/arm64`, actual Poppler 25.03.0). It creates one disposable read-only client
with 512 MiB, one CPU, 80 processes, 64 MiB temporary storage and only the isolated
iaia/public-S3 networks and credentials. It does not install or download anything.

```sh
python3 rebuild/extraction/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/iaia/app_password \
  --storage-network dentro-autonomous-20261117-d1_clients \
  --storage-credential-file /tmp/dentro-autonomous-20261117-1050/storage/clients/public.json \
  --storage-endpoint http://s3:8333 --storage-bucket b31-official-synthetic -- \
  -m unittest rebuild.extraction.test_runtime -v
```

The normal Python entry point is `-m rebuild.extraction.cli`:

- `enroll --source S --listing L --publication ID --item-digest SHA --content-digest SHA`
  creates/reuses the current run and returns its ID.
- `work --run ID --max-pages N` processes at most 100 pages; optional `--page N`
  selects one page. Completed/cached pages do not trigger extraction again.
- `read --run ID` returns the first bounded metadata page without doing work.
- `retry-exhausted --run ID --reason TEXT` grants an explicit operator retry
  budget, retaining global lifetime attempts and the recorded reason.

Tests retain unique synthetic source/run fixtures and reuse the genuine existing
two-page ReportLab PDF with test-only byte comments. They exercise actual C→D1
storage, Poppler, separate PG connections, process exit after a committed page,
reverse completion, actual stored EMATER, shared aliases, global/local expiry,
atomic rollback, bounded reads, policy changes and failures. Expected text stays
in tests. Global policy-revision tests must run sequentially against this shared
isolated candidate; the revision changes are deliberate operator actions.

The strongest alternative was one source-bound extraction lease per origin.
It was rejected after an actual concurrent-alias probe ran Poppler twice for one
input/page before cache population. The separate global execution lease preserves
source-bound authorization while sharing the expensive public work. Crash recovery
can still repeat a physical attempt whose result never committed; logical evidence
is immutable and deduplicated. OCR, table/reading-order validation, capacity/fairness
under production load and deletion/retention remain later gates.
