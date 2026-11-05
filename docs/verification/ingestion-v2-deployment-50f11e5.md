# Compatibility deployment — 2026-11-05

Commit `50f11e599c20f45fad51fd81230c448c988f025c` is deployed and resumed on the bare metal, with schema 36. **The v2 collection routes remain inactive.** This installs verified application code; it does not certify source coverage or activate the redesigned crawler. Later menu, employer-parser and native-preview-retention commits remain local.

## Verified results

- 26 containers across 23 captured CPU/application/browser services use the verified images, including all four preparation-worker replicas.
- All 419 committed backend files matched in all three images. The independently generated Git manifest SHA256 is `cce6effa0221a54eb23c527765570de5b5f006510dabddf0409d22668725406f`.
- The schema command returned schema 36 with activation unchanged. Production retained zero ingestion routes, zero ingestion jobs and zero v2 workspaces during verification.
- All 74 protected containers retained their configuration, running/stopped state and PID. This includes GPU consumers. No GPU, driver, clock, Docker or systemd configuration changed.
- Account, upload, saved-record, regional-preference and selected-source signatures matched. Catalog revisions remained monotonic.
- Staged localhost health, development login, account, preferences, catalog and discoveries returned HTTP 200. Configured locations remained saved; the catalog returned its four previously published items, with publication pending false. The slowest measured staged request was discoveries at 0.528 seconds.
- After writer resume, localhost health, login, preferences and catalog again returned HTTP 200.

| Image family | Immutable image ID |
| --- | --- |
| Runtime | `sha256:45abb3f96e852ddc0ba093e607ab9d83d1856c38cf3bff15dc2e3f563a5b6920` |
| Documents | `sha256:649c8030b78d2cc335e3bdaaedb1fb309e5f2f1a8577006800ea544f309599d1` |
| Browser | `sha256:2b361576aaf9835efededb3e6e074ab7e4247a960e72c2e4c0ec19511f5b5d04` |

The browser retains its original `10001:10001` runtime user. The runtime/document images retain root execution. Existing dependencies were reused; no package or model was installed.

## Backup and operating command

The full custom-format database backup contains 9,062,184,610 bytes, SHA256 `b80a9d9ebfd11bbaa221fa60c52533039609ee993a7b7429a707ea5bf5365fc7`. Its complete checksum was independently rechecked and `pg_restore --list` passed. This proves backup integrity and readable archive metadata, not a new full restoration rehearsal.

Private backup, image manifests, original configuration, staged and final verification receipts remain under:

`/home/iaia/dentro-maintenance/ingestion-deploy-50f11e5-20261105T222243Z`

`/home/iaia/dentro-current` points to `/home/iaia/dentro-releases/50f11e5-20261105T222243Z`. The durable launcher `/home/iaia/dentro-compose` embeds the preserved Compose chain and pinned override. It accepts only explicitly named captured CPU services, for example:

```sh
/home/iaia/dentro-compose up api preparation-worker
```

It refuses global startup, arbitrary flags and GPU-service names. It does not change `.env` defaults; plain Compose from an old checkout can still recreate old images. Existing Docker restart policies retain the deployed containers across reboot.

The automatic image-only rollback window closed when writing workers resumed. Recovery after that point must account for any newer registry definitions and data; the helper refuses an unsafe automatic rollback. The old images, environment and full backup remain retained.

The alternative was recreating every service together. It was rejected because checking the new API while writers remained stopped preserved a safe staging rollback window and avoided restarting unrelated GPU consumers.
