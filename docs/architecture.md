# Repository and deployment boundaries

Use one monorepo with independently deployed services. Keep the existing folder structure; separate repositories would make database, crawler, and API contract changes harder to release together at this stage.

| Code | Runs on | Responsibility |
| --- | --- | --- |
| `frontend/` | Cloudflare Pages, when published | Browser interface; calls the public API |
| `backend/app/main.py` | Bare metal currently; Oracle is planned | Authentication, catalog, profiles, administrative requests |
| `backend/app/dispatcher.py` | Bare metal | Creates durable jobs |
| `backend/app/worker.py` | Bare metal, separate containers by worker kind | Collection, coverage checks, source discovery, sample validation |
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

Open **Administração → Confirmar publicadores oficiais** in the browser. The administrator opens **Conferir evidências**, checks the publisher and the linking institution page, corrects institution, scope, power, state, or municipality, and records a reason. **Confirmar fonte oficial** requires an explicit identity check and a public evidence URL. **Rejeitar fonte** requires a reason and excludes that source from collection and verification. Decisions record the reviewer, timestamp, evidence URL, and source revision. Concurrent changes require reopening the review rather than overwriting fresh evidence. Filters and cursor pagination expose later candidates; the page refreshes only when requested.

Authority and extraction are separate. An approved publisher without a working reader remains unavailable for collection. A current successful sample test can provide the mapping automatically after authority approval, without another authority decision. Sources are not silently added to personal research. Rejected sources remain auditable and can be reconsidered by an administrator.

The validation worker reads direct PDFs, literal hidden form fields, embedded PDF resources, query-based PDF URLs, and observed download links. These resources also work in the actual collection parser through declarative `publication_links`. Requests stay on explicitly allowed hosts. Configured exclusion words reject manuals and help documents; samples require extractable dated gazette text. A manual that merely mentions a diary is not a valid edition. Version 2 results supersede the previous validator; bootstrap schedules older results for rechecking without overwriting source authority or account choices.

The browser shows sample excerpts, original files, archived copies, and failure reasons under **Leitura pelo crawler · Responsabilidade da engenharia**. This is an engineering status, not a request for the administrator to write code. **Solicitar novo teste de leitura** queues a worker test; **Atualizar lista** retrieves the result. Scanned PDFs still require an OCR implementation. Arbitrary JavaScript interfaces, inaccessible servers, and unfamiliar APIs may still need engineering work; confirmation does not remove those limitations. A successful sample does not certify all editions, pagination, legal authority, or four-year historical coverage.

`GET /api/admin/registry` exposes filtered pages; `POST /api/admin/registry/{id}/decision` records authority decisions. `POST /api/admin/registry/{id}/revalidate` queues reading tests. Archived evidence access is authenticated and restricted to files referenced by that source. HTML evidence is served as plain text rather than executing source scripts. `GET /api/admin/discovery` exposes research attempts, and its retry endpoint requests new source discovery rather than revalidating an existing channel.

Additional discovery providers and institutional directories can extend the inventory without city-specific code. The initial service does not establish that every federal or indirect-administration institution has been inventoried. Known broken channels remain visible through coverage checks; finding replacement publishers may require an explicit discovery retry.

# Git workflow

Use Conventional Commits: `feat(discovery): ...`, `fix(api): ...`, `test(workers): ...`, and `docs: ...`. Keep one logical change per commit. The initial commit records the existing system as a baseline; it does not invent historical commits for work done before Git existed.

Secrets, downloaded user materials, database files, dependency directories, and build output are ignored. Commit public source fixtures and reproducible seeds. Deploy a committed revision and label its image with that revision. Keep runtime configuration and volumes outside release checkouts.
