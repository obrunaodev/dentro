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
