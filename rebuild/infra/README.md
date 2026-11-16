# B1.1 isolated PostgreSQL foundation

This is the database-only rebuild foundation: two independent Compose projects,
not an API or browser. B1.2 owns the app/web shell and B1.3 owns application
migrations. No legacy Compose file, service, credential or volume is reused.

Each project contains one pinned PostgreSQL 16 Alpine container, a scoped volume
and an internal network. There are no published host ports. Separate deployment
hosts need only their own side's directory, never the other side's files.
The image must already be available locally; `pull_policy: never` prevents an
implicit download. The digest is the locally inspected official image revision.

## Private setup

Run from the repository root. Choose a fresh external directory whose parent
exists; paths accept letters, digits, slash, dot, underscore and hyphen.

```sh
python3 rebuild/infra/manage.py init --directory /tmp/dentro-b11-private
python3 rebuild/infra/manage.py config --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py config --directory /tmp/dentro-b11-private --side iaia --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side iaia --instance local
```

`init` creates owner-only 0700 directories and 0600 files, with independent
256-bit random admin and app secrets per side. It refuses to overwrite anything.
`compose.env` contains identity and secret file paths, never credential values.
Keep these files outside git and out of logs. On separate hosts copy only the
selected side directory under the same private parent path; validation and Compose
need no files from the other side. The launcher rejects missing settings, altered
identities, foreign secret references, unsafe permissions and malformed secrets
before starting Compose. Compose independently requires all four settings.

The names are `dentro-rebuild-b11-<instance>-vps` and
`dentro-rebuild-b11-<instance>-iaia`. Reuse the same instance and secret directory
for a restart. Secret files initialize a **new** data directory only; changing a
file is not credential rotation for an existing volume. Rotation is a later
explicit database operation. Local Compose secrets are file mounts, not an
external secrets manager.

The application roles are `dentro_vps_app` / `dentro_iaia_app`, each restricted to
its corresponding database. They have CONNECT and USAGE/CREATE in `public`, so
future migrations can create owned tables; they cannot create roles/databases or
bypass row security. There are no application tables at bootstrap. Administrator
passwords satisfy image initialization, but network administrator login is denied;
local administration requires the container's postgres OS identity.
A root entrypoint copies only that side's application secret into a postgres-owned
0600 file on a private RAM-backed mount before the official image drops root;
this avoids relying on Compose changing host file ownership. No application
process should receive the admin secret. It also copies the bootstrap into a
separate RAM-backed initialization directory with mode 0644, so the official
entrypoint sources it reliably even when Desktop bind mounts report inconsistent
execute permissions. The health check authenticates the app
role over TCP and executes `SELECT 1`.

## Verification and retained fixtures

```sh
python3 -m unittest discover -s rebuild/infra -p 'test_*.py' -v
python3 rebuild/infra/verify_runtime.py --directory /tmp/dentro-b11-private --instance local
python3 rebuild/infra/manage.py stop --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py stop --directory /tmp/dentro-b11-private --side iaia --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side iaia --instance local
python3 rebuild/infra/verify_runtime.py --directory /tmp/dentro-b11-private --instance local --after-restart
```

The runtime verifier uses the candidate's normal password-authenticated TCP entry
point. It checks actual PostgreSQL 16 execution, staged bootstrap permissions and
private RAM-backed credential ownership before and after restart.
It proves own login, denied opposite password/identity/database,
maintenance/template denial and denied role/database creation. It retains one row
in `public.b11_verification_fixture` per database. Repeated verification preserves
that row, and `--after-restart` checks its exact value. Tests never remove volumes
or fixtures. Stop only these named candidates when finished; existing workloads
are outside this tool's scope. Direct psql integration clients can run in the
corresponding candidate network with only that side's app credential.

## Native compatibility fallback

If Docker storage prevents creating containers, existing local PostgreSQL tools
can verify the same SQL and app HBA without changing Docker or existing services:

```sh
python3 rebuild/infra/verify_native.py init --directory /tmp/dentro-b11-private --root /tmp/dentro-b11-native
python3 rebuild/infra/verify_native.py restart --directory /tmp/dentro-b11-private --root /tmp/dentro-b11-native
python3 rebuild/infra/verify_native.py stop --directory /tmp/dentro-b11-private --root /tmp/dentro-b11-native
```

This creates two fresh clusters on unused loopback ports, recorded in
`ports.json`. It runs the unchanged bootstrap script with the secret file path supplied through
a quoted environment setting, and adds an OS-user peer map for local administration. Application
TCP rules and SQL are unchanged. Data and logs remain in the external root after
stop. This fallback is compatibility evidence for the installed PG version;
it does **not** prove the pinned PG16 container or close the Compose acceptance
gate. Failed Docker attempts may leave candidate-only networks/empty volumes;
there is no automatic deletion or host-wide cleanup.

Alternative considered: one container with two databases uses fewer resources,
but shares the administrator and failure boundary. Separate projects match the
approved host ownership split and permit independent lifecycle verification.

## Observed verification environment (2026-11-16)

Docker 24.0.7 / Compose 2.23.3-desktop.2 initially failed with full Docker storage.
After authorized unused build-cache cleanup, the actual pinned PostgreSQL 16.16
container exposed a Desktop bind execution permission failure during bootstrap.
The RAM-backed bootstrap copy fixes that failure; fresh instance
`review20261116b` boots both candidates and passes authenticated TCP isolation and
privilege checks. Both candidates were stopped and started through the normal
launcher; the runtime verifier then checked their original fixture bytes and
recreated private RAM-backed files successfully.
The partial `review20261116` VPS volume is retained separately;
never reuse it as a successfully bootstrapped database. Both instances use the
retained private configuration at `/tmp/dentro-b11-review20261116-2`.
