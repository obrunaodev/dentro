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

Provider responses, visited pages, discovery attempts, and candidate provenance are archived. Request budgets, delays, traversal depth, and retry intervals come from the database policy initialized by `discovery_policy.json`. Candidate publishers remain pending until reviewed through the administrative registry API.

The validation worker tests explicitly linked PDF samples using the existing PDF extractor. A readable, dated gazette sample permits a proposed generic HTML collector mapping. This does not certify pagination, every edition, four-year history, or the publisher's legal authority. Scanned PDFs, unsupported interfaces, failures, and inconclusive documents receive distinct results. These workers do not bypass CAPTCHA or disable TLS verification.

`GET /api/admin/discovery` exposes target counts and recent attempts. `POST /api/admin/discovery/{target_id}/retry` queues explicit research. `GET /api/admin/registry/pending` exposes candidates and proposed definitions. After reviewing evidence, an administrator can submit the complete entry to `PUT /api/admin/registry/{id}` with `expected_revision`, `authority_status: "approved"`, and a checked definition. Sources become available to matching users; their saved account configuration is not silently changed.

Additional discovery providers and institutional directories can extend the inventory without city-specific code. The initial service does not establish that every federal or indirect-administration institution has been inventoried. Known broken channels remain visible through coverage checks; finding replacement publishers may require an explicit discovery retry.

# Git workflow

Use Conventional Commits: `feat(discovery): ...`, `fix(api): ...`, `test(workers): ...`, and `docs: ...`. Keep one logical change per commit. The initial commit records the existing system as a baseline; it does not invent historical commits for work done before Git existed.

Secrets, downloaded user materials, database files, dependency directories, and build output are ignored. Commit public source fixtures and reproducible seeds. Deploy a committed revision and label its image with that revision. Keep runtime configuration and volumes outside release checkouts.
