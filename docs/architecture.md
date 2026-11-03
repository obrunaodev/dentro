# Repository and deployment boundaries

Use one monorepo with independently deployed services. Keep the existing folder structure; separate repositories would make database, crawler, and API contract changes harder to release together at this stage.

| Code | Runs on | Responsibility |
| --- | --- | --- |
| `frontend/` | Cloudflare Pages, when published | Browser interface; calls the public API |
| `backend/app/main.py` | Bare metal currently; Oracle is planned | Authentication, catalog, profiles, administrative requests |
| `backend/app/dispatcher.py` | Bare metal | Creates durable jobs |
| `backend/app/worker.py` | Bare metal, separate containers by worker kind | Collection, coverage checks, source discovery, sample validation, AI source assessment |
| `backend/app/catalog_projection.py` | Bare-metal CPU workers | Prepare changed concursos and publish cached catalog generations independently |
| `backend/collectors/` | Worker containers | Reusable publishing protocols and document collection |
| `backend/reference_data/` | Bootstrap container | Versioned seed data; PostgreSQL owns operational updates |
| `compose.yaml` | Bare metal | PostgreSQL and service lifecycle |

```mermaid
flowchart LR
    Browser --> Frontend
    Frontend --> API
    API --> PostgreSQL
    Scheduler --> PostgreSQL
    Workers <--> PostgreSQL
    Workers --> Publishers
    Workers --> PrivateDocuments
```

The API and workers share domain code and database contracts. They are separate processes, not separate products. Workers do not need an additional HTTP API merely because they run on another host. The planned Oracle API must reach storage through a private connection; that connection and cross-host document access are not deployed yet. PostgreSQL remains unpublished to the Internet.

Deploy frontend changes independently from backend images. API and workers may use the same backend image with different entrypoints. Database changes must remain compatible while containers are replaced. Discovery tables are additive, and bootstrap imports never replace reviewed source definitions or saved user preferences.

# Source discovery

`registry-init` initializes targets from every registered IBGE locality and configured power, plus existing institutional portals. Known publication channels are marked `source_known`, which means identified, not validated or exhaustive. Missing targets generate `discovery` jobs. Municipal judiciary targets are excluded by policy because they are not a separate municipal power.

The discovery worker queries a configurable structured provider, then follows bounded observed links from candidate websites. The initial free provider is Wikidata: municipality codes and state identifiers locate website claims, while institutional relationships distinguish powers. Wikidata is a discovery directory, not the source of truth for official publications. Its omissions, stale claims, network failures, and unavailable HTTPS sites remain observable gaps; no domains are guessed.

Provider responses, visited pages, discovery attempts, and candidate provenance are archived. Request budgets, delays, traversal depth, and retry intervals come from the database policy initialized by `discovery_policy.json`.

Manual overrides remain available in **Administração → Confirmar publicadores oficiais**; normal account setup does not require reviewing sources individually. The administrator opens **Conferir evidências**, checks the publisher and the linking institution page, corrects institution, scope, power, state, or municipality, and records a reason. **Confirmar fonte oficial** requires an explicit identity check and a public evidence URL. **Rejeitar fonte** requires a reason and excludes that source from collection and verification. Decisions record the reviewer, timestamp, evidence URL, and source revision. Concurrent changes require reopening the review rather than overwriting fresh evidence. Filters and cursor pagination expose later candidates; the page refreshes only when requested.

Authority and extraction are separate. An approved publisher without a working reader remains unavailable for collection. A current successful sample test can provide the mapping automatically after authority approval, without another authority decision. Compatible sources are selected automatically for configured accounts. Rejected sources remain auditable and can be reconsidered by an administrator.

The validation worker reads direct PDFs, literal hidden form fields, embedded PDF resources, query-based PDF URLs, and observed download links. These resources also work in the actual collection parser through declarative `publication_links`. Requests stay on explicitly allowed hosts. Configured exclusion words reject manuals and help documents; samples require extractable dated gazette text. A manual that merely mentions a diary is not a valid edition. Version 3 prioritizes edition navigation over unrelated PDF links; bootstrap schedules older results for rechecking without overwriting source authority or account choices.

The browser shows sample excerpts, original files, archived copies, and failure reasons under **Leitura pelo crawler · Responsabilidade da engenharia**. This is an engineering status, not a request for the administrator to write code. **Solicitar novo teste de leitura** queues a worker test; **Atualizar lista** retrieves the result. Sparse or damaged PDF pages now use CPU-only Poppler rendering and Portuguese/English Tesseract OCR; unreadable pages remain explicitly partial. Arbitrary JavaScript interfaces, inaccessible servers, and unfamiliar APIs may still need engineering work; confirmation does not remove those limitations. A successful sample does not certify all editions, pagination, legal authority, or five-year historical coverage.

`GET /api/admin/registry` exposes filtered pages; `POST /api/admin/registry/{id}/decision` records authority decisions. `POST /api/admin/registry/{id}/revalidate` queues reading tests. Archived evidence access is authenticated and restricted to files referenced by that source. HTML evidence is served as plain text rather than executing source scripts. `GET /api/admin/discovery` exposes research attempts, and its retry endpoint requests new source discovery rather than revalidating an existing channel.

Additional discovery providers and institutional directories can extend the inventory without city-specific code. The service does not establish that every federal or indirect-administration institution has been inventoried. Failed reader validation queues a `source_repair` job on the source-agent consumer. That job gathers publication links observed on the source and its provenance page; the local model selects a candidate index, rather than supplying an arbitrary URL. An independent identity check requires a literal quotation, and the publication validator must download and extract a dated edition before the registry mapping changes. Existing working readers, human rejections, and concurrent revisions are preserved. Results and archived evidence appear under **Correção automática** in the source evidence view and are stored in `registry_sources.payload.automatic_repair`. A failed repair remains excluded, with its concrete network errors retained. The same model/version is checked at most once per day when validation requests another repair. This path does not yet infer arbitrary API request parameters or execute JavaScript interfaces.

# Git workflow

Use Conventional Commits: `feat(discovery): ...`, `fix(api): ...`, `test(workers): ...`, and `docs: ...`. Keep one logical change per commit. The initial commit records the existing system as a baseline; it does not invent historical commits for work done before Git existed.

Secrets, downloaded user materials, database files, dependency directories, and build output are ignored. Commit public source fixtures and reproducible seeds. Deploy a committed revision and label its image with that revision. Keep runtime configuration and volumes outside release checkouts.


# Account collection workflow

The browser asks only for government levels, powers, and locations. The API resolves IBGE identities, loads the researched IT vocabulary from PostgreSQL, stores account preferences, and queues `research` work. No search terms or source URLs are needed from the user. Saving or explicitly refreshing also prioritizes discovery and reading tests for the selected scope. The scheduler reconciles configured accounts every five minutes so newly usable sources become subscriptions automatically.

`source-agent` runs the `agent` worker kind on bare metal. Research jobs immediately subscribe existing usable registry mappings. Separate `source_assessment` jobs use the configured local Ollama model to inspect newly fetched provenance text. An accepted identity requires an observed link to the candidate, a literal evidence quotation, and an affirmative institution/territory/power assessment. The model cannot change geography, invent URLs, configure readers, or override human decisions. Uncertain candidates remain excluded with the reason saved in `registry_sources.payload.agent_assessment` and revision history. The administration evidence view displays the model, explanation, quotation, and archived page. Reading validation remains a separate prerequisite for enabling a newly approved source.

`GET /api/collection/status` reports account selection state, active sources, candidates awaiting proof, and sources without a reader. Catalog updates occur through quiet data requests rather than page navigation. Collection still uses the durable PostgreSQL queue, daily checks, forced refresh, and existing five-year backfill.

`DENTRO_AUTO_ADMIN=1` enables the testing-only automatic admin session endpoint; it uses `DENTRO_BOOTSTRAP_PASSWORD`. The default is disabled. This bypass must be disabled before opening registration or publishing a protected administration interface. Automatic login does not change account ownership of settings, profile, or materials.

The deployment must allow the API and source-agent containers to reach the host's Ollama listener. On the current host, UFW retains its Internet denial for TCP 11434; a more specific allowance permits only the Compose bridge subnet/interface to reach the bridge gateway on that port. `DENTRO_INFERENCE_UPSTREAM` points to that gateway; application clients use the private inference service through `DENTRO_OLLAMA_URL`. Recreating the Docker network requires updating that scoped rule and runtime URL.

Concurso identity continues to use exact official opening evidence and institution/notice identifiers, preserving aliases and linked publications. A diary edition URL alone is not a contest identifier: it may contain unrelated official acts. Documents are shown oldest first by recorded publication date, with unknown dates last and explicitly labeled. Chat retrieves relevant chunks throughout every accessible document, plus the selected contest's recorded facts and publication index; unavailable PDF text is never invented.

The original shared model is `qwen3.6:35b-a3b` (Q4_K_M, vision-capable), downloaded into host Ollama storage rather than Git or the application image. Its weights remain available for rollback. PDF extraction now selects `qwen3.8:27b-q4_K_M` from a separate model store; see [deployment measurements and limits](pdf-model-upgrade.md). Chat and source agents remain paused in that deployment. The older `dentro-assistant` template workaround is not applied to either vision model. GPU clocks remain unchanged.

Chat preserves unconfirmed IT-role status explicitly, links metadata citations to official evidence, recognizes grouped citations, and hides model protocol reasoning blocks. Source assessment cache entries expire when the configured model or assessment policy changes.

Model alias setup uses the documented [Ollama create API](https://docs.ollama.com/api/create) and the upstream [template thinking fields](https://github.com/ollama/ollama/blob/main/template/template.go). The legacy-prefix match is checked before modification; unfamiliar templates fail explicitly.

# PDF extraction and GPU admission

The approved container packages are Poppler and Tesseract with Portuguese/English language data. Native extraction uses reading order rather than fixed-column layout. Only sparse or damaged pages require OCR. Each pass permits 20 uncached OCR pages and a 180-second budget; content-addressed page caches let later passes advance through long scans. Low-confidence or unreadable pages produce a partial status, not fabricated text. Archived full PDFs are integrity-checked and re-extracted on chat access; isolated acts retain their original boundaries and need recollection to change their extraction. Raw archives are immutable.

Chat ranks overlapping passages across all authorized pages using normalized vocabulary and BM25-style relevance. It selects at most 16 passages and 24,000 characters; this is retrieval, not a claim that the language model read an entire diary. Citations retain the original document and page number.

Enable Compose's `gpu` profile and set `DENTRO_GPU_ADMISSION_DIR` to a shared host directory. The private inference container serializes Ollama requests with FIFO tickets and kernel file locks. It checks available VRAM/activity, unloads models after inference, and returns an explicit busy error if admission or capacity times out. The PostgreSQL collection queue remains unchanged. OCR uses CPU and does not occupy this GPU queue.

`deploy/gpu-worker-admission.override.yaml` augments the existing image worker's Compose configuration and pinned image. It mounts the same admission directory, joins the private inference network, and wraps its inspected pipeline initialization and job boundaries. It preserves the optional telemetry launcher; existing model files must already be present. Apply only after the current generation completes. Worker results and broker acknowledgements retain their existing behavior, including possible redelivery after an interrupted acknowledgement.

This protection is cooperative: every GPU inference client must use the gateway or the same lock. Direct Ollama calls or unmodified GPU processes can bypass it. Dedicated GPU partitioning was rejected because the image pipeline uses both cards; memory polling alone cannot prevent two services from starting simultaneously. Persistent image-model weights can remain resident, so inference also requires sufficient measured free memory before starting.

# Contest publisher restrictions

A contest library admits its configured official publisher, the specifically identified institution, and the explicitly declared organizer. Being public, ending in a government suffix, or appearing anywhere in a page is insufficient. Authority chains retain the observed link, parent publisher, role, and literal evidence in `source_authorities`. Officially linked files may live on a separate storage service; authorization applies to the exact file, not the storage website. Social networks are excluded even when an official footer links them.

Resumed discovery queues apply the same policy before I/O. Existing unrelated documents remain archived for audit but are excluded from the official library and chatbot. Older external documents without retained authority evidence require recollection rather than automatic trust. Merely blocking a list of social domains was rejected because that would still admit news, advertising, and unrelated publishers.

The assistant retries an empty model completion once under the same GPU lock. Exhausted capacity and inference timeouts have distinct errors, and the browser displays the API error instead of replacing every failure with a generic content warning. A retry is bounded; it does not guarantee that the model will always answer.

# Isolated model runtime

The `gpu` profile includes a private `model` container pinned to Ollama 0.40.13. It shares weight blobs read-only with the existing host installation; `model-init` copies legacy manifests once into a separate `model_metadata` volume so runtime migration cannot modify the host metadata. No model port is published. The inference gateway remains the application entry point and holds the GPU lock through unloading.

`DENTRO_MODEL_METADATA_STORAGE` optionally selects a dedicated absolute metadata
directory instead of the default named volume. A model upgrade can then use a
separate downloaded store without replacing the host's existing weights or
metadata. `DENTRO_MODEL_STORAGE` still selects the directory containing the
read-only `blobs` mount. Keep the previous environment and model store for
rollback; the image does not contain model weights. The model container defaults
to four CPU cores, 40 GiB RAM and an 8192-token default context, configurable
through `DENTRO_MODEL_CPUS`, `DENTRO_MODEL_MEMORY` and `DENTRO_MODEL_CONTEXT`.

`DENTRO_VISION_MODEL` selects PDF transcription independently of chat and source
assessment; when unset, it retains the existing `DENTRO_OLLAMA_MODEL` fallback.
Applying `deploy/pdf-vision.override.yaml` after the CPU-only override resumes
the private model, admission gateway and single vision worker. It allows the
CPU preparation/layout/OCR stages to enqueue vision fallbacks while leaving the
source agent and GPU layout services paused. Apply only after the chosen model
has passed an isolated PDF evaluation and GPU capacity has been made available.
The override requires `DENTRO_MODEL_GPU_DEVICES` to identify the tested CUDA
devices. The GPU lease still reserves exclusive admission; selecting one model
GPU alone does not permit an uncoordinated workload on the other card.

`tools/evaluate_pdf_model.py CASES --model MODEL --output REPORT` compares
explicitly supplied reference facts and the unchanged production OCR checks.
It uses the existing GPU lease, writes a private report after each case, and
does not modify production documents or PostgreSQL. The committed scan and
salary-table cases are under `tests/fixtures/pdf_model_cases.json`; references
must come from inspected source pages, not the model being evaluated. Passing
these selected facts does not prove complete accuracy on every page.

`DENTRO_INFERENCE_BATCH_SECONDS` bounds the inference work of a one- or two-request
batch. Its default remains 90 seconds; configured values must be between 30 and
270 seconds, leaving part of the PDF client's 300-second response window for
cleanup and delivery. A slower model needs a measured budget rather than an
unbounded retry. GPU admission and confirmed model unloading remain mandatory.
Set `DENTRO_INFERENCE_STOP_GRACE` to cover the selected batch budget and model
unloading; its default remains 180 seconds. The PDF override gives the vision
worker 330 seconds to finish a bounded request before shutdown.

`DENTRO_VISION_REQUESTS_PER_BATCH` controls requests per HTTP call independently
of pages per queued job. Its default remains two; the PDF override uses one so
existing two-page jobs and regional recovery also respect the slower model's
request budget without rewriting queue history. Only one- or two-request calls
are allowed. Page results still use the same independent acceptance checks.

The PDF override also enables `DENTRO_VISION_VERIFY_REGIONS=1`. Transcriptions
that fail independent OCR verification then use the same bounded two-region,
four-region recovery as truncated responses. A four-region rejection is retained
as unaccepted evidence with its original PDF; it is not retried indefinitely or
promoted into the catalog. The default outside this override remains disabled.
An explicitly requeued rejected page can be reconsidered when its recorded
vision model differs from the configured one. Already accepted page evidence
remains untouched; changing the model alone does not erase checkpoints.

`DENTRO_INFERENCE_UPSTREAM` selects this private model service. `DENTRO_INFERENCE_AUXILIARY_UPSTREAM` optionally names the existing host server so idle model memory is released under the same lock before a handoff. The image worker retains its host-server connection. Consumers that bypass the lock remain outside this coordination contract.

An optional server refusing its TCP connection is treated as stopped, with no resident model to unload; the shared lock and GPU capacity checks still apply. Other auxiliary failures and every primary-server failure block inference. Gateway failures log their exception class without request bodies. If container GPU queries fail while host queries succeed, recreate the affected container and verify GPU visibility before retrying inference.

The model-container health check requires both a successful GPU query and a responsive model server. A model-list response alone cannot detect CPU fallback. Docker reports repeated failures as unhealthy; this check does not automatically recreate a container that loses GPU access.

GPU-enabled Compose services request `nvidia.com/gpu=all` through native CDI, without legacy `gpus` requests. Both devices remain visible so the existing physical-device indices and admission locks retain their meaning. This requires CDI enabled in the Docker daemon and a valid NVIDIA specification in `/var/run/cdi/nvidia.yaml`.

`tools/gpu_cdi_host.py check DIRECTORY` validates the candidate daemon configuration and the four candidate/recovery packages. `apply DIRECTORY`, run with sudo, backs up host settings under `/var/backups/dentro-gpu-cdi`, drains only Dentro GPU consumers and AI clients, installs the pinned toolkit, generates CDI and enables live restore before restarting Docker. It refuses maintenance while another project has an active GPU container and verifies other container states/PIDs after the restart. The driver, cgroup driver and registered legacy NVIDIA runtime remain unchanged. The four toolkit packages receive a narrow version pin above Pop!_OS's priority so a later package operation cannot silently restore the old toolkit.

Docker configuration reload is asynchronous: activation waits for live restore before restarting the daemon. Explicit CDI specification directories support the installed Docker 26 configuration. If preparation stopped after package installation, `resume BACKUP_DIRECTORY` completes activation without reinstalling packages or replacing the original recovery snapshot.

Host preparation tests native CDI across a systemd reload in a disposable, network-isolated container while legacy GPU consumers are drained. Then validate legacy GPU compatibility, recreate Dentro's four GPU services, and resume only previously running AI clients. Cisca, BH Maps and other projects retain their existing configurations and intentional states. `rollback BACKUP_DIRECTORY` restores the cached old packages and saved configuration with live restore through the recovery restart; GPU containers must be drained first. The rollback command does not start workloads automatically.

The 2026-11-01 activation passed the disposable CDI test before and after `systemctl daemon-reload`, but its final preservation check failed: Docker restarted several Dentro CPU workers, including the scheduler. Live restore being enabled did not guarantee that every existing process survived this restart. The check must remain strict; do not rerun `resume` merely to clear this error after CDI has activated. Inspect daemon logs, worker progress and unrelated service state before resuming workloads. Cisca's OCR process retained its PID and its health endpoint responded successfully; BH Maps remained stopped. A separate, network-isolated test of the existing BH Maps image performed CUDA tensor operations on both GPUs through the legacy runtime. Dentro's GPU services were then recreated with native CDI, while intentionally stopped CPU extraction workers remained stopped.

If Docker Hub is unavailable, `deploy/ollama-runtime.Dockerfile` packages the official Linux release archive into the existing application base image. The archive must match the size and SHA-256 digest published by the corresponding GitHub release asset before building; model weights are not included. Replacing the shared host installation was rejected because it would change the runtime used by unrelated applications.
