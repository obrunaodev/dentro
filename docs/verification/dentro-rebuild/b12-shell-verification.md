# B1.2 minimal application shell · 2026-11-16

**Verified in local isolation.** Sol Low created the [application shell](../../../rebuild/app/README.md); Sol High independently verified its source and actual containers. The browser at http://127.0.0.1:18122 loads the PT-BR React shell and shows “Conexão verificada” after an authenticated PostgreSQL query through the same-origin API proxy. Parent observed the rendered browser page. No account or catalog records were introduced.

## Deployment boundary

Project `dentro-rebuild-b12-local` contains one FastAPI/Uvicorn/psycopg API container and one static React/TypeScript/Vite nginx container. Only web publishes a loopback port, 18122. The API joins the existing VPS database network and its own application network. The browser/web service receives no credential mount. API receives only the VPS app credential file and a password-free DSN for `dentro_vps_app` on `dentro_vps`. It receives no iaia or administrator credential, Docker socket or legacy host tree.

The build reused existing artifacts, installed no packages and downloaded no new runtime. Node 24.21.0, Vite 8.3.5, React 19.3.1 and TypeScript 5.9.3 built the frontend. Existing API dependencies are FastAPI 0.162.0, Uvicorn 0.54.0 and psycopg 3.3.6. The builder checks the reviewed local base image ID and installed direct dependency versions against the existing lockfile. It does not revalidate every installed transitive package.

The API base is the existing heavyweight amd64 runtime, checked against image ID `sha256:510eb6033655057ba8de8b498d2ea7d7b33bdc8faa82c353aae954c469a98e26`. Only the new entry point is used. The local Compose manifest explicitly selects amd64. The web base is pinned nginx. Production image provenance, host architecture and 1 GiB capacity qualification remain release gates. Serving the static application through its own container preserves the approved web/API deployment boundary.

## Verified behavior

- Backend startup requires PostgreSQL configuration and a successful real query. Missing DSN, SQLite DSN, reserved timeout overrides, wrong identity, missing secret, wrong password and unreachable PostgreSQL failed before startup completed. No SQLite fallback was invoked.
- Each health request performs bounded authenticated SQL and returns only `{"status":"ready","database":"postgresql"}` or a sanitized 503. One API process has an eight-request concurrency ceiling, two-second connect budget and 1.5-second statement timeout.
- Independent loss-of-connectivity testing used a separate disposable API container. It returned 200 before isolation, 503 within 0.10 seconds after only its own PostgreSQL network attachment was disconnected, then 200 after reconnection. Database and main-candidate networks were untouched.
- Runtime role query confirmed `dentro_vps_app` on `dentro_vps`, with all five elevated-role flags false. The VPS database retained its B1.1 fixture tables and rows; no application tables were introduced.
- Root and assets loaded through the proxy; unknown API route returned 404. Browser status showed the real connection result. The page performs one bounded check and retries on explicit page reload.
- TypeScript `--noEmit`, Vite build and the offline image build succeeded. Six real acceptance tests passed. Parent rerun with the documented `VPS_APP_PASSWORD_FILE` returned `Ran 6 tests in 4.345s`, followed by `OK`.
- Candidate-only web/API stop/start restored same-origin HTTP 200 and database readiness. Both new containers remain running.
- All 45 pre-existing container IDs, running states, start times and restart counts match the baseline, including both B1.1 databases. Browser assets, configured container environment and logs contained none of the four private database credential values.

## Reproduce and identify

Follow the [README](../../../rebuild/app/README.md) for the offline build and launch. Tests require the same external VPS app-secret path used by Compose:

```sh
VPS_APP_PASSWORD_FILE=/tmp/dentro-b11-review20261116-2/vps/app_password python3 -B -m unittest discover -s rebuild/app -p 'test_*.py' -v
```

The reviewed 16-file source manifest has SHA-256 `a7f3e03ee052c780468fcaaf906abe55595545dfa07e1ff5657acd0f0e457198`. To reproduce it, sort the tracked `rebuild/app` file paths lexicographically, construct one UTF-8 line per file as `<file SHA-256>  <repository-relative path>\n`, then hash the concatenated lines. Generated assets and the local node_modules link are excluded from git and container build contexts where applicable.

| Built image | Image ID |
|---|---|
| API | `sha256:088ccd1c558b4c72e255a3e8b548255f71a4561ab9207cabc29ec827821dd9d8` |
| Web | `sha256:dfd23bdc45b870e6f45bdf3701d117a04f6d8d6f1296c95622c9e1a617471a8f` |

Sol High accepted B1.2 within the 45-minute cap after correcting startup availability checks, the DSN allowlist and the checked offline build path. B1.3 application migrations, B2 catalog delivery, account controls and later private/research workflows remain open. This receipt covers local development and isolated integration only.

Final source review expanded compressed CSS, HTML, JSON and JSX into readable source, and placed Inter/Geist at the start of the font stack without a font download. Sol High verified semantic equivalence apart from that font preference, byte equality between served assets and the rebuilt dist, and unchanged baseline services. Final independent regression output was `Ran 6 tests in 4.908s`, followed by `OK`. The source manifest and web image above identify this final revision.
