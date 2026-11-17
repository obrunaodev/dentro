# D2 leased native evidence verification · 2026-11-17

Implemented `rebuild/extraction` and append-only iaia migrations 0037–0043.
The [author actual CPU/S3/PG output](d2-native-extraction-tests.txt) returned
`Ran 15 tests in 4.621s`, followed by `OK`. The parent independently reported
`Ran 15 tests in 4.316s` / `OK`; independent QA reported
`Ran 15 tests in 9.107s` / `OK` with no blocking finding. These are isolated
candidate results, not deployment, GPU, production capacity or fact approval.

The [README](../../../rebuild/extraction/README.md) records the exact disposable
dual-network CPU runner and normal enroll/work/read/retry commands. It uses the
existing cached `linux/arm64` CPU image
`sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550`,
actual Poppler 25.03.0, 512 MiB memory, one CPU and only the new isolated iaia PG
and public-S3 networks/credentials. No install, download, GPU or existing service
change was needed. Migrations replayed with zero further changes.

The tests exercise genuine two-page synthetic PDF bytes through normal C
discovery and D1 storage. Test-only PDF comments give independent fixture digests;
expected text remains in tests. Page 2 completes before page 1, and metadata
assembly still orders them correctly. Persisted word chunks retain exact original
page numbers, source hash, actual tool version, coordinates and decision policy.
A real child exits after committing page 1; resume processes only page 2 and adds
no duplicate evidence for page 1. The retained official EMATER C→D1 PDF also reaches
the actual native adapter and yields persisted page words.

Separate PG connections prove expiry/token rotation prevents an older worker
from changing a checkpoint. An actual SQL failure after candidate insertion
rolls candidate and decision writes back and records a failed page. A one-second
lease expires during a deliberately delayed SQL write; the final expiry check
rolls every checkpoint effect back, and a fresh claim resumes successfully.
Ordinary native failure retains its source intent/reason/next repair step while
another page proceeds. Policy change during native work blocks the old result;
new policy decisions reuse the independent extraction cache.

An initial QA alias probe observed two actual Poppler calls for one input/page
before cache population. The corrected global execution lease coalesces that
in-flight work by digest/page/region/method/configuration, independently of source
and policy. The actual concurrent-alias regression now records one expensive
call; a busy alias consumes zero intent attempts, an independent page remains
available, and the waiting alias later uses the committed cache. Three global
attempts exhaust across aliases. Explicit operator retry retains lifetime attempt
count and reason. Crash recovery may repeat a physical attempt whose result never
committed; no claim of exactly-once physical execution across crashes is made.

Review also caught an optional execution-flag bypass. Commit now derives the key
and context from PG and uses the actual page token; only an already stored matching
canonical candidate may bypass a new execution lease. Actual expired-global-token
tests strip or forge incoming execution fields and still produce no candidate,
decision or checkpoint.

Candidate assessment/canonical hashing occurs before transaction locks; current
context, policy, source and both lease clocks are rechecked immediately before
atomic persistence. The shared canonical source metadata resolver performs no raw
C PDF fetch on claim/commit/read; a real PG subclass rejects any such query in the
test. Actual S3 bytes are still rehashed before new extraction. Document lists
return bounded metadata only (default 20, maximum 100), status uses SQL aggregates,
and one-page word reads are separately bounded (default 200, maximum 1000).
Reads invoke no extractor.

`native_evidence` means literal word/geometry evidence under a recorded policy.
Reading order remains tool order; table interpretation, OCR/layout recovery,
domain facts, catalog publication, private data, production load/fairness and
retention/deletion are not established by this gate. `git diff --check` returned
no errors. The strongest alternative—source-bound execution alone—was rejected
after the concrete alias duplication counterexample.

The parent also ran the actual native adapter on all pages of five retained
collector fixtures, [88 pages in total](evidence/d2-native-corpus-20261117.json).
Eighty-seven yielded native candidates; the single image-only page yielded
`native_text_empty` and remained unresolved. No document inspection or page
extraction error was observed. This is a bounded fixture check, including old
historical test material and a synthetic two-page PDF. It does not establish
current-concurso coverage, correct reading order, complete table recovery or
semantic accuracy. No fixture answer was added to runtime discovery inputs.

The parent then exercised the [normal retained official source](evidence/c-d2-official-replay-20261117.json)
through C material selection, D1 promotion, D2 enrollment, page work and saved
word consultation. The 87,512-byte PDF has 33 pages. All 33 reached native
checkpoints under policy revision 10; page 1 reused the global cache and pages
2–33 invoked the native adapter. Re-enrollment created zero jobs, the repeated
worker was idle and no further native call ran. Metadata remains paginated and
the first ten saved words were read without invoking extraction. This is an
isolated retained-source replay, with no contest/fact admission or catalog
publication. C's two capped transfers and unknown historical branch remain
unresolved rather than becoming successes through this downstream replay.
