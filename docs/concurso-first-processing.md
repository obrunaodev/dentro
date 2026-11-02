# Concurso-first processing

## Admission and browser behavior

`DENTRO_CONTEST_FIRST=1` retains a preliminary concurso identity and its official
document inventory before full extraction. An explicit issuer and edital number
identify an edition; otherwise the official publication URL provides a provisional
identity. Later evidence can join provisional identities while retaining aliases
and publication provenance. A shared listing page is not itself one concurso.

The authenticated browser shows these records under **Em verificação**, separately
from the eligible active catalog. Unknown IT roles, workplace, employment regime
and registration status remain explicit. A preliminary record is not confirmation
that a concurso is current or eligible. Saved account regions and powers filter
this view; uncertain federal workplaces remain visibly unconfirmed.

Opening notices and authorizations can create records. Amendments, results and
other later acts attach to an existing identity. Temporary selections, procurement
and competitions unrelated to recruitment cannot create preliminary concursos.
Known closed, finalized or cancelled concursos do not enter deeper processing.
The existing five-year discovery window remains in force.

## CPU pipeline

1. Retain discovery metadata and related official file links in PostgreSQL.
2. Prioritize opening notices, authorizations, amendments and lifecycle evidence.
   Past exams and answer keys stay in the inventory for analysis on demand.
3. Download admitted files with shared URL deduplication and disk-reserve checks.
   Previously queued downloads can move into the foreground when their concurso
   becomes identified; unrelated legacy downloads keep their separate budget.
4. Inspect the first PDF page with native Poppler text extraction. Use CPU Docling
   when that inspection needs layout recovery. Keep this evidence separately from
   complete-document extraction, including page count and original URL.
5. Admit at most two persistent concurso sessions. Each session advances one file
   at a time and waits for its extraction, layout or OCR continuation before
   advancing. PostgreSQL retains job and session progress across worker restarts.
6. Feed accepted evidence into the existing classification/publication checks.
   Readable text alone does not establish complete extraction or eligibility.

The details endpoint returns the document inventory, first-page preview and ordered
publication timeline. Undated publications sort after dated publications. Failed
inspection stays visible as recovery work; it does not become a successful result.

## Temporary CPU-only deployment

Compose uses `deploy/cpu-only.override.yaml` after the GPU override. The dedicated
triage and layout containers each have two CPU cores and 4 GiB RAM, use the CPU
document image and have no GPU device requests. `CUDA_VISIBLE_DEVICES` is empty.

`DENTRO_AGENT_ENABLED=0` prevents agent/vision execution and new vision recovery
jobs. The API reports this through `/api/runtime`; the browser disables chat and
the chat endpoint returns an explicit unavailable response. GPU extraction,
inference, model and source-agent services remain stopped behind the `gpu-paused`
profile with zero replicas. Changing the environment flag alone is not a complete
GPU-service restart procedure.

## Deterministic fetch recovery

Deferred document fetches first try the observed URL. Timeouts keep the existing
bounded exponential retries, with the request timeout increasing from 10 to at
most 30 seconds. Missing URLs, PDF viewers returning HTML and missing configured
HTML containers enter a separate recovery path. It examines at most two already
known official pages and attempts one uniquely supported replacement. It does not
search the web, invent endpoints, relax HTTPS/host restrictions or call an agent.

Replacement evidence must match an edital identity on a focused page, a specific
filename, or a direct unambiguous viewer embed. Generic publisher directories do
not establish identity from an edital number alone. A changed HTML container is
accepted only when a semantic `main`/`article` heading matches the expected edital.
Shared replacements are rechecked against each publication's own source authority.

Each failure/recovery receipt is stored in `worker_jobs.payload.fetch_recovery`.
It includes the requested URL, category, outcome and observed replacement evidence;
the inspected official page is archived with its checksum. An unresolved URL,
unsupported binary, oversized response or unverified redirect stops identical
immediate retries. Link registration respects a 24-hour hold before another normal
collection can enqueue the same failed resource. Temporary network failures retain
their normal bounded retry schedule.

The authenticated **Ver documentos e andamento** view shows these outcomes and
uses the verified replacement link when available. Unsupported format/size means
the current reader needs engineering support; it does not mean the full file was
downloaded or processed. There is no new administrative repair screen. Existing
file-size and disk-reserve protections remain in place. Explicitly dated old assets
and FAQ pages are rejected before requests; historical research retains its exemption.

The alternative was agent-based link repair. Deterministic recovery was chosen
first for reproducible evidence, bounded work and compatibility with the GPU pause.
Verification passed 65 recovery/workspace tests against isolated PostgreSQL
(`Ran 65 tests in 31.737s`, `OK`), 50 collector tests (`Ran 50 tests in 0.374s`,
`OK`), and 47 frontend tests. TypeScript checking and the production build passed.

The additive database structures are `contest_workspaces`,
`workspace_publications`, `workspace_documents`, `workspace_triage` and
`workspace_scan`. Retained observations are imported in leased batches of 200.
This is an ongoing import, not a claim that nationwide discovery is complete.

## Verification

Release `b0d763e` passed the workspace suite against isolated PostgreSQL:

```text
Ran 49 tests in 21.441s
OK
```

Frontend verification reported `# tests 47`, `# pass 47`, `# fail 0`.
TypeScript checking and the production build exited successfully. A separate
CPU-only Docling smoke test processed one page in 13.075 seconds; that is a sample
measurement, not an ETA for the backlog.

The alternative was to wait for complete extraction before displaying each
concurso. Preliminary records were chosen so a difficult supplementary file does
not hide a discovery; the separate eligibility checks remain necessary.
