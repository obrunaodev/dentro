# CPU-only ingestion v2 workers

This override defines five opt-in worker services. It does not activate ingestion routes, change existing services, build images, download models, or stop GPU workloads. Nothing in this file has been activated on production.

| Service | Worker mode | Concurrent jobs | CPU limit | RAM limit |
| --- | --- | ---: | ---: | ---: |
| `ingestion-listing-worker` | `ingestion-listing` | 1 | 1 | 1 GiB |
| `ingestion-admission-worker` | `ingestion-admission` | 1 | 1 | 2 GiB |
| `ingestion-download-worker` | `ingestion-download` | 2 | 1 | 2 GiB |
| `ingestion-cpu-worker` | `ingestion-cpu` | 2 | 2 | 4 GiB |
| `ingestion-layout-worker` | `ingestion-layout` | 1 | 2 | 4 GiB |

The five limits sum to 7 CPUs and 13 GiB RAM; these are ceilings, not resource reservations or an expected continuous load. CPU admission still uses the existing PostgreSQL processing policy, which allows at most two controlled processing turns across these workers. This override does not enlarge that policy. Each worker gets 150 seconds to stop, exceeding the current 120-second processing deadline plus 10-second termination grace. Native extraction and OCR use the runtime image; layout uses the existing CPU Docling image with its model volume mounted read-only. Neither image receives GPU devices; AI agents are disabled in these new consumers. The existing scheduler and catalog publisher remain responsible for dispatch and public snapshot publication.

Use the same Compose project name, environment file, base file, and existing overrides as the installed deployment, then append this override last. Do not omit the installed overrides: doing so could select different runtime settings. Do not use an unqualified `up` command: Compose could also start default services. The examples below show only the two repository files; retain any additional files already used by the deployment.

Prerequisites: the application/schema and runtime image must contain the v2 worker modes; `DENTRO_IMAGE` and `DENTRO_EXTRACTION_IMAGE` must refer to the intended existing release images; `extraction_models` must already contain the approved Docling models. Keep the existing `DATABASE_URL`, volume names, browser endpoint and Compose project identity. An image tag's existence does not prove that its application code is current. A source must independently pass its typed-reader, source-ownership and cohort activation gates before these consumers may process it.

Configuration-only check (does not start or replace containers):

```sh
docker compose -f compose.yaml -f deploy/ingestion-v2.override.yaml --profile ingestion-v2 config --format json
```

After the deployment inventory, rollback preparation, image checks and source activation gates have passed, start **only** the new consumers. `--no-deps` avoids restarting the existing registry initializer or database, and `--no-build --pull never` prevents an implicit image change:

```sh
docker compose -f compose.yaml -f deploy/ingestion-v2.override.yaml --profile ingestion-v2 up -d --no-deps --no-build --pull never ingestion-listing-worker ingestion-admission-worker ingestion-download-worker ingestion-cpu-worker ingestion-layout-worker
```

Verify each new service's logs and queue results before considering a source cohort active. An idle worker does not certify complete source coverage. In this repository the modes are implemented, but the commands above are operator instructions, not evidence of a deployment.

To stop only these added consumers while preserving database, archives, jobs and other services:

```sh
docker compose -f compose.yaml -f deploy/ingestion-v2.override.yaml --profile ingestion-v2 stop ingestion-listing-worker ingestion-admission-worker ingestion-download-worker ingestion-cpu-worker ingestion-layout-worker
```

Stopping consumers does not roll back source routes. Any activated cohort must use the existing fenced route rollback procedure separately; do not reactivate legacy consumers for that source by merely stopping these workers.
