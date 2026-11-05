# Application deployment — 2026-11-05

Commit `3dc6d9deff047a7e4560263198e47f51ae11e5fa` is deployed on the bare metal. This installs the current application and additive schema while preserving the existing collection route. **The redesigned v2 collection pipeline is not activated:** production has zero ingestion routes. This deployment does not certify source coverage or the complete ingestion specification.

## Deployed and verified

- 26 containers across 23 application, worker and browser services use the new release.
- The schema command returned `{"schema_version": 31, "activation": "unchanged"}`.
- All 350 pinned backend file hashes matched in each of the runtime, document and browser images.
- All 74 protected containers retained their running/stopped state and PID, including the running BH Maps worker and Dentro inference gateway. GPU services, clocks, Docker and NVIDIA configuration were not changed.
- Account, uploaded-document, saved-record, preference and selected-source table signatures matched before/after. Catalog revision remained monotonic at `195` during the check.
- Server and localhost proxy health checks returned `{"status":"ok","storage":"postgresql"}`.
- Development login, account, regional preferences, catalog and discoveries returned HTTP 200. Preferences remained configured; the authenticated catalog returned four existing items.
- A later strict table-signature check detected the research worker updating the selected-source timestamp. Comparing the actual payload with the predeployment backup found the same 162 definitions, no additions, removals or changed fields. Users, uploads, saved records and regional preferences still matched their original signatures; all protected container states/PIDs still matched. This follow-up is saved as `followup-verification.json` in the maintenance directory.
- The real CPU Docling smoke on the bare metal reported `Ran 2 tests in 27.630s` and `OK`, offline with two CPUs, four GiB RAM and the existing model volume. Existing sparse-region OCR and deprecation warnings were emitted; the assertions passed.

| Image | Immutable image ID |
| --- | --- |
| `dentro-runtime:3dc6d9d` | `sha256:131cbacf4602b1b64f4f9e3d236c291d6956924138c1ecb8a4b1136c534c7aaf` |
| `dentro-documents:3dc6d9d` | `sha256:8039bea47ae42db91cc782c7d5ce09f485d2d1b5beaffe785b89bb5a558b0d4c` |
| `dentro-browser:3dc6d9d` | `sha256:611134d51d4f2f5f9b5a31d531d678703f5ca097c37a097e2065196bf124272f` |

## Preserved recovery material

The existing `database-20261105T153917Z.dump` backup passed its SHA-256 check and `pg_restore --list` before deployment. It is a predeployment backup; this check is not a new full restore rehearsal. The deployment also retained a schema dump, private container/configuration inventories, original environment, old image references and account-data signatures under:

`/home/iaia/dentro-maintenance/ingestion-deploy-3dc6d9d`

The release is `/home/iaia/dentro-releases/3dc6d9d`; `/home/iaia/dentro-current` points there. Explicit runtime/document/browser image defaults were updated; the inference image was preserved. Runtime environment, commands and CPU/RAM limits were checked against the existing containers before replacement. Compose uses a private environment override to avoid inheriting new flags into the existing semantic service.

The saved maintenance helper supports image restoration with:

```sh
python3 /home/iaia/dentro-maintenance/ingestion-deploy-3dc6d9d/dentro_release_deploy.py rollback /home/iaia/dentro-maintenance/ingestion-deploy-3dc6d9d /home/iaia/dentro-releases/3dc6d9d 3dc6d9d
```

This recovery action was prepared, not executed. It restores saved images/environment/release reference and preserves database additions; it refuses legacy restoration after v2 routes have been activated. A later v2 activation requires its fenced cohort rollback procedure. No production database, archive or job was deleted or broadly reset.

The alternative was to switch production source ownership during the application update. It was rejected because the integrated source, browser and cohort migration gates are still incomplete; installing the compatibility release first keeps the current catalog and processing available.
