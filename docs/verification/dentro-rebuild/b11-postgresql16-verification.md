# B1.1 PostgreSQL 16 verification · 2026-11-16

**Accepted in local isolation.** This receipt resolves the [earlier checkpoint](b11-postgresql-checkpoint.md). Bruno explicitly approved deleting only unused Docker build cache. One `docker builder prune --force` completed successfully and reported `Total: 7.133GB`. Before and after cleanup, existing image IDs and volume names matched, and all 42 existing container identities, running states, start times and restart counts matched.

Sol Low resumed from the retained private configuration. The first actual PG16 initialization exposed a bind-mounted bootstrap failure: `/bin/sh: bad interpreter: Permission denied`. Its partial volume and stopped container remain preserved. The existing host script already had mode 0644, so changing its host mode would not address the observed behavior. The root wrapper now copies the read-only source into a dedicated tmpfs with container-native mode 0644; the official entrypoint sources that copy. The application secret is separately staged as postgres-owned 0600 inside a private 0700 tmpfs directory. Host secret files retain their permissions.

## Actual runtime

| Item | Verified result |
|---|---|
| Image | `postgres:16-alpine@sha256:f377d590e5474681d4d7838635031a2b50647923b7abfa803ce9b5ff35d5c663` |
| Server | PostgreSQL 16.16, actual authenticated SQL on each side |
| Image ID | `sha256:dc638cdfb3aa32b6ff16a84de36d866b2c9f1089da8b6f23b060f874d3e1e8ce`, arm64 |
| Projects | `dentro-rebuild-b11-review20261116b-vps`, `dentro-rebuild-b11-review20261116b-iaia` |
| Databases / application roles | `dentro_vps` / `dentro_vps_app`; `dentro_iaia` / `dentro_iaia_app` |
| Credentials | Four distinct retained random admin/app secrets; each container mounts only its own side's files |
| Reachability | No published host ports; distinct internal networks and distinct named data volumes |
| Privileges | Own TCP login and schema writes passed; no superuser, role/database creation, replication or row-security bypass |
| Denied connections | Wrong/opposite password, opposite identity/database, maintenance/template databases and administrator TCP access |
| Persistence | Author fixtures and independently written reviewer rows survived candidate-only stop/start |
| Final state | Both new candidates healthy and running; partial failed candidate and native compatibility data preserved |

The retained private directory is `/tmp/dentro-b11-review20261116-2`. Use instance `review20261116b` with the [documented launcher](../../../rebuild/infra/README.md). Do not substitute the partial `review20261116` VPS volume. Password values remain outside the repository and receipt. Inspection verified no credential values in Compose Config.Env or candidate logs. Administrative process environment was not established by inspection and is not an acceptance claim.

## Verification

Sol High independently repeated authenticated SQL isolation and privilege checks, inspected actual version/image/mounts/tmpfs permissions, wrote separate markers and verified their exact contents after the coordinated restart. The normal launcher rejected missing/invalid configuration, foreign credential paths and unsafe permissions before startup. The regression for bootstrap staging checks that even an executable source becomes a byte-identical non-executable staged copy.

Parent rerun:

```text
PASS: vps server version
PASS: vps staged bootstrap and private tmpfs credential
PASS: vps fixture survives restart
PASS: iaia server version
PASS: iaia staged bootstrap and private tmpfs credential
PASS: iaia fixture survives restart
Ran 10 tests in 0.171s
OK
PASS: all 42 pre-existing container states and all pre-existing image IDs/volumes preserved.
```

Commands were `python3 -B rebuild/infra/verify_runtime.py --directory /tmp/dentro-b11-review20261116-2 --instance review20261116b --after-restart` and `python3 -B -m unittest discover -s rebuild/infra -p 'test_*.py'`. Shell syntax and scoped diff whitespace checks also passed. No application schema migration, application/web shell or remote deployment was performed. B1.2 and B1.3 remain separate gates. B1.1 completed within the resumed 45-minute cap.

## Reviewed revisions

| Changed file under `rebuild/infra` | SHA-256 |
|---|---|
| `README.md` | `a1cbd677e5f006906f221921292950b7febfbfedb8e74e09eb9ec0628fd1a8c6` |
| `compose.yaml` | `09d3a3dd0707d7de3544dfd37d4e994d7a33887cabf83c554a665296f30c1347` |
| `entrypoint.sh` | `8c61177c5d049de4e3d0bc124db64def14db1bf553464099d1358725b2c96b38` |
| `test_config.py` | `6254b7635e2bbda9371c0a1e358384df6bbce344420364ccb45686bcaeffd579` |
| `verify_runtime.py` | `5916e46cfc61e62223332b9477bf0873534bedb0066c9c71691c56e08141b5bc` |
