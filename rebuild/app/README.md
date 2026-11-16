# B1.2 isolated application shell

Local candidate only: Python FastAPI/Uvicorn/psycopg and TypeScript/React/Vite,
served through one nginx origin at http://127.0.0.1:18122. The browser checks
`/api/health`; this API executes bounded PostgreSQL SQL using only the VPS app
role. Missing, malformed, wrong-identity or unreachable PostgreSQL configuration
fails startup. Later database errors yield a small 503 without connection details.
There is no catalog data, login, account management, worker or application schema
migration. B1.3 owns migrations; B1.1 fixtures remain unchanged.

## Offline build and launch

Prerequisites are the already installed dependencies in `frontend/node_modules`,
with approved versions recorded in `frontend/package-lock.json`. The build helper
checks direct package versions; it does not revalidate every installed transitive
package against the lockfile.
No package installation is needed or permitted by this workflow. Node 24 is
required for Vite 8. Verify the local runtime base ID before building:

```sh
export VPS_APP_PASSWORD_FILE=/tmp/dentro-b11-review20261116-2/vps/app_password
NODE_BINARY=/Users/bruno/.nvm/versions/node/v24.21.0/bin/node python3 rebuild/app/build.py
docker compose -f rebuild/app/compose.yaml up -d --no-build --pull never
python3 -B -m unittest discover -s rebuild/app -p 'test_*.py' -v
```

The builder checks the exact local API image ID and installed direct dependency
versions against the existing frontend lockfile, creates the dependency symlink
only if absent, and invokes TypeScript and Vite. Set `NODE_BINARY` to your Node 24
executable when your default node is older. Generated `dist` and the symlink are ignored;
the web image contains only the built static assets and nginx configuration.
The API image reuses an installed amd64 runtime (FastAPI 0.162.0, Uvicorn 0.54.0,
psycopg 3.3.6). This transitional base is large and contains older project files;
the candidate imports only `/opt/rebuild/main.py` and uses its own command.
A lean image and 1 GiB capacity qualification remain later work, not B1.2 evidence.
No downloads or new dependencies are part of these commands.

## Boundaries and configuration

The separately named Compose project is `dentro-rebuild-b12-local`. Only web has
a loopback-published port; API has no published port. Web connects to its own edge
network and the internal application network. API connects to the internal app
network and the existing isolated B1.1 VPS database network; it cannot reach the
iaia database network. The DB hostname is the exact retained B1.1 candidate container,
not the ambiguous `db` alias shared by Compose projects. A separate-host deployment
must supply its own reviewed Compose configuration; this is not a production rollout.

Only `/run/secrets/vps_app_password` is mounted into API, using the retained
owner-only VPS application secret. No iaia/admin secret, Docker socket, host tree,
legacy application mount or browser credential is used. No secret is copied into
build contexts. `DATABASE_DSN` deliberately contains no password and accepts exactly
`host`, `port`, `dbname`, `user`; only port 5432 and `dentro_vps` / `dentro_vps_app`
are accepted. A single DNS hostname or IPv4 address is supported. Rejecting other
libpq options prevents caller configuration from weakening fixed timeout bounds.

One API process admits at most eight concurrent requests, each with a two-second
connection budget and 1.5-second SQL statement limit. The proxy has a five-second
read timeout. Database health is checked during startup and on every health call;
a health success is actual authenticated SQL, not container liveness. The frontend
shows a checked, pending or unavailable state, with a five-second fetch deadline.
Reloading the page retries the check. No automatic retry or status freshness claim
is provided by this shell.

Stop/start only these two candidate containers for restart verification; do not
stop or change either B1.1 DB or any legacy workload. No command here removes data.

Alternative considered: serve React from FastAPI to remove nginx. The separate
static web and same-origin API proxy follow the approved deployment boundary and
keep browser assets independent of API runtime dependencies.
