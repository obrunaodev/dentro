# Daily official rechecks and catalog verification · November 18, 2026

This receipt records the first isolated run. The later [preview release receipt](preview-automation-release-20261118.md) records the localhost activation and the remaining coverage checks.

The [seven-source pilot](c-official-source-pilot-20261118.md) records two live acquisition runs, the new DOU PDF bridge, and the independent ALMG and Belo Horizonte evidence checks. New probes verified publication evidence without admitting a contest. The retained TRF6 replay remained a separate supported full-pipeline control.

## Daily source worker on iaia

A new isolated PostgreSQL 16 database and CPU worker recorded the first scheduled observation with a two-day overlap ending November 17. The database and worker both use `unless-stopped`. The worker and its database use separate volumes and networks from the existing applications. No GPU was assigned to the worker.

| Enrolled official scope | November 18 observation | Next scheduled day |
| --- | --- | --- |
| Diário Oficial da União | Complete, two days checked | Nov 19 |
| Jornal Minas Gerais | Complete, one checked day and one verified empty day | Nov 19 |
| Diário Oficial de Belo Horizonte | Complete, one checked day and one verified empty day | Nov 19 |
| Assembleia Legislativa de Minas Gerais | Complete | Nov 19 |
| Câmara Municipal de Belo Horizonte | Complete | Nov 19 |
| Federal legislative archives | Incomplete after bounded retry | Nov 19 |
| Prefeitura de Belo Horizonte recruitment archive | Incomplete after bounded retry | Nov 19 |

The scheduler records each outcome in `dentro_iaia_source_recheck_observation` and resumes the same day from committed listings. Partial states retain the source gaps and retry evidence. The next overnight cycle has not yet been observed. The running source reference is `10f6e3c`. The remote runtime is the new `dentro-dailyofficial20261118-source` worker and `dentro-rebuild-b11-dailyofficial20261118-iaia-db-1` database.

## Catalog reconciliation and transport

Two separate disposable PostgreSQL authorities ran the new catalog workers. iaia restored the previously verified public EMATER evidence into the isolated candidate and applied the additive migrations. The reconciler validated the saved proof and queued sequence 1. The authenticated VPS API committed it and returned exactly one row. The test discarded the first acknowledgment, then replayed the same event and acknowledged sequence 1. The row retained code 501, 3 vacancies, R$ 5.516,72, status `verification_pending` and disabled selection.

The test revoked the exact issuer route on the disposable iaia copy. The bounded reconciler queued hold sequence 2, and the ordered sender delivered and acknowledged it. The authenticated catalog then returned zero matching rows. The original revision stayed in the evidence history. A separate PostgreSQL and HTTP test verified restoration with a newer paired review, rejection of the old proof, transaction rollback before commit, and replay with the same acknowledgment.

The first live scheduling observation and the catalog proof used separate isolated databases. The catalog workers have not been enabled on the public or existing preview endpoints. Daily discovery still needs a validated admission or approved replacement for new evidence to reach the catalog. A previously reviewed replacement needs a fresh paired proof after expiry or competing evidence. Automatic renewal from unchanged bytes with new receipts is not implemented. An independent Astra review confirmed that selecting the newest observation globally would silently alter the provenance of existing proofs.

The strongest alternative was one cron command to fetch sources and update the catalog. Separate observed source schedules and ordered catalog delivery allow an unavailable source to retry independently, while catalog updates remain bound to verified evidence and the exact committed acknowledgment.

The [worker configuration](../../../rebuild/automation/compose.yaml) exposes no ports. The [operator guide](../../../rebuild/automation/README.md) describes enrollment, evidence retention, credentials and state. PostgreSQL evidence, I/O receipts and test logs are retained under `/private/tmp/dentro-daily-check.27ZCZ2` and the new isolated runtime on iaia. The integration suite on freshly provisioned PostgreSQL returned `Ran 14 tests in 20.962s` and `OK`. The authenticated VPS API and wire tests returned `Ran 21 tests in 44.403s` and `OK`. All 18 unrelated drafts matched their prior hashes.
