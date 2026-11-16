# B1.1 PostgreSQL checkpoint · 2026-11-16

**Historical checkpoint, resolved.** The [subsequent PostgreSQL 16 verification](b11-postgresql16-verification.md) records authorized cache cleanup, the container bootstrap fix and successful acceptance. The original incomplete evidence below is retained.

**Incomplete.** Sol Low implemented the [isolated database foundation](../../../rebuild/infra/README.md). Sol High verified its configuration and actual PostgreSQL 14.13 compatibility. The required PostgreSQL 16 Compose boot failed before the first container could be created, with `no space left on device` under Docker's overlay storage. The host itself reported 89 GiB free. Docker reported 7.133 GB of unused build cache. User approval for deleting that cache was requested and remains pending at this checkpoint.

The two Compose projects each define a pinned PostgreSQL 16 image, independent application and administrator secrets, an internal network and a scoped volume. No host ports are published. Four random passwords are held in private external files. Missing configuration, cross-side secret references and unsafe file permissions fail validation. The root entrypoint copies only the current side's app secret into a postgres-owned private tmpfs file before handing control to the official entrypoint. Actual execution of that final wrapper remains unverified.

## Verified evidence

- `python3 -B -m unittest discover -s rebuild/infra -p 'test_*.py'` returned `Ran 9 tests in 0.024s` and `OK`.
- Both configurations passed the normal launcher's `config` action. `sh -n` passed for the bootstrap and entrypoint.
- Two fresh native PG14 clusters executed the unchanged final bootstrap SQL. Own authenticated TCP logins passed. Incorrect passwords, opposite identities/databases, maintenance/template access and role/database creation were denied.
- Sol High wrote independent markers and restarted both native candidate clusters; both markers survived. This proves PG14 compatibility only.
- The reviewer stopped both native candidate sets and preserved their data. All 42 pre-existing Docker containers retained their IDs, running states, start times and restart counts.
- Separate projects were retained over a single container with two databases to preserve independent administrator and lifecycle boundaries.

## Resume identity

| Item | Retained location or identity |
|---|---|
| Compose projects | `dentro-rebuild-b11-review20261116-vps`, `dentro-rebuild-b11-review20261116-iaia` |
| Private configuration | `/tmp/dentro-b11-review20261116-2`; contains secrets, never copy into git or logs |
| Native data, stopped | `/tmp/dentro-b11-native20261116`, `/tmp/dentro-b11-native20261116-final` |
| Failed Docker attempt | Only the candidate VPS database network and empty named volume were created |
| Unused partial configuration | `/tmp/dentro-b11-review20261116`; do not use or overwrite |
| Target image | `postgres:16-alpine@sha256:f377d590e5474681d4d7838635031a2b50647923b7abfa803ce9b5ff35d5c663` |

After Docker capacity is resolved with authorization, use the retained configuration and instance `review20261116`. Start each side with `manage.py up`, run `verify_runtime.py`, stop/start only the two candidates and run the verifier's `--after-restart` check, as documented in the README. Independently inspect mounted credentials, network/volume separation and existing service states. Preserve the retained fixtures. Record actual PG16 image, authenticated results and wrapper behavior before accepting B1.1. Never infer that the native fallback proved those container boundaries.

## Final reviewed revisions

| File under `rebuild/infra` | SHA-256 |
|---|---|
| `compose.yaml` | `40ceda699ca352b5f8af05319f88e0394acd20db21ea6b41a0e896b6a7401ad7` |
| `entrypoint.sh` | `29fa4f9500ed331162a90bd317f9a158e9ea103302f29d24ff3f89eb90ffc16e` |
| `bootstrap.sh` | `589715c4a7018a0848240033b7149a4e18c97c50782b723923a90541e9ef690d` |
| `pg_hba.conf` | `41271537ab5b59acfa1c4626b37572e3500e70c27f836e667a4b7653fd23e595` |
| `manage.py` | `6f338815adb2583a4f6f61759d9523967932b4b8134aeb1daf128c14e7efc49d` |
| `test_config.py` | `d38bd483701ce32775a8859b046761b36c2e115693dae1bac258d4ace1e985c6` |
| `verify_runtime.py` | `0d851d581921e8412d826efae3fc4cf55c303e27226b5b3488346ef48d85508d` |
| `verify_native.py` | `997f056210fd68a765860e0f18e5518f109bef5547ef8f01d6bb662844fdcc07` |
| `README.md` | `b1e8e2271947efb213ac9da27b686e9ee37801c69a8c3795abdff6d34ed1aa4f` |

No schema migration, browser/API shell, remote deployment or existing service change occurred. B1.2 and B1.3 remain open. The checkpoint was prepared within the 45-minute cap.
