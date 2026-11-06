# Phase four: official-source coverage audit

Audit date: 2026-11-06. **Coverage validation failed.** This report identifies demonstrated omissions, stale lifecycle information and gaps in the source inventory. It does not certify that all matching concursos have been found.

## Actual deployment and search scope

The bare metal still runs compatibility release `50f11e5` from `/home/iaia/dentro-releases/50f11e5-20261105T222243Z`. Production has no configured v2 routes and zero `discovery_records`. The 576 existing workspaces belong to the older workflow; their existence is not evidence that v2 is deployed. Phase three validated v2 in isolation only.

The saved account selects federal, state and municipal scopes; Executive, Legislative, Judiciary and autonomous institutions; Minas Gerais and Belo Horizonte. **DF is not in the persisted state selection.** The audit did not silently change it. Federal authorization entries with unconfirmed locations can still be displayed under the existing rules. A state selection does not select every municipality in that state.

Production access was read-only. No catalog records, source settings, queue states, source permissions, GPU services or deployment routes were changed.

## Measured coverage evidence

The consistent PostgreSQL snapshot is [ingestion-v2-phase-four-runtime.json](ingestion-v2-phase-four-runtime.json). It contains public source metadata, scope choices and queue counts; it omits user profiles, password hashes, document bodies and configured request headers.

| Measurement | Result | Meaning |
| --- | ---: | --- |
| Selected registry entries | 162 | Source rows, not 162 independently verified institutions |
| Reachable at the last endpoint check | 159 | A successful HTTP request does not prove useful publication content |
| Registry `collection_status = unvalidated` | 162 | No validation claim can be made from that registry field; this is not proof that all requests fail |
| Latest selected legacy collection receipts | 197 | Query/context variants can produce several receipts per source |
| Receipts with `listing_complete = true` | 176 | Completion of their declared legacy listing/window, not five years of official coverage |
| Selected sources without a matching recorded collection | 1 | The military-justice gazette entry has no matching receipt in the bounded latest-run audit |
| Canonical or legacy workspaces | 576 | 352 queued, 212 excluded, 9 redirected and 3 finished |
| Stored opportunities | 28 | Includes historical, review and alias rows; not the active catalog count |
| Captured public active API items | 4 | Receita, Bacen, ANPD and CGU authorization entries |
| Queued link-related jobs | 1,154,844 | Sum of `contest_attach`, `document_link_attach` and `document_links` in the snapshot; not a processing ETA or proof of worker deadlock |

Source rows by selected government scope:

| Scope | Executive | Legislative | Judiciary | Autonomous |
| --- | ---: | ---: | ---: | ---: |
| Federal | 41 | 2 | 68 | 1 |
| Minas Gerais | 23 | 4 | 8 | 6 |
| Belo Horizonte | 2 | 7 | 0 | 0 |

These rows cover all requested categories syntactically, but do not establish a complete institution inventory. In particular, no IFMG or CEFET institution portal is in this saved selection. The selected TRF6 entry points to the homepage rather than the specific staff-concurso directory. Most selected HTML definitions have no declared listing container or pagination: 150 lack `listing_tag`, `listing_class`, `json_ld` and `pagination` configuration. That is a reader-configuration warning, not a claim that each page requires pagination.

The three failed bare-endpoint checks are municipal DOM HTTP 400, state DOE HTTP 401 and TRT9 HTTP 403. The first two are parameterized APIs: their actual configured collection receipts include successful/partial requests, so the bare endpoint status alone must not be reported as complete protocol failure. This is consistent with `coverage_worker.check_source` calling the registry URL without the collector's configured request. TRT9's 403 remains a recorded access gap; this audit did not bypass it.

## Concursos compared with official evidence

The nine-case evidence set and verified runtime identities are in [ingestion-v2-phase-four-comparison.json](ingestion-v2-phase-four-comparison.json). This is an audit dataset, not an application allowlist or a manual insertion into the catalog.

| Concurso | Official evidence | Dentro finding |
| --- | --- | --- |
| **IFMG 1077/2026** | [Current institution page](https://portal.concursos.ifmg.edu.br/edital/ver/168) lists computing teaching specialties at MG campuses and registration through 13 November 2026. The opening PDF cites the statutory framework. | **Confirmed missing active opportunity.** Its DOU publication was found, but workspace `discovered-1e526fe750bad59536e688f2` remains queued with `notice_id = null`; no institution-portal source is selected. |
| **Bacen authorization 2026** | [MGI authorization notice](https://www.gov.br/gestao/pt-br/assuntos/editoria-defeso-eleitoral/publicadas-portarias-que-autorizam-concurso-na-receita-federal-e-no-banco-central) | Already stored and returned by the public active API. IT specialties and locations remain unconfirmed; not a demonstrated missing authorization. |
| **ANPD authorization 2026** | [Official authorization announcement](https://www.gov.br/anpd/pt-br/assuntos/noticias/primeiro-concurso-publico-para-carreira-propria-da-anpd-e-autorizado) and retained DOU record | Already stored and returned by the public active API. The web research tool received a maintenance page from the news URL, so current agency-site enumeration remains unverified. |
| **CGU 1/2026** | [Institution concurso page](https://www.gov.br/cgu/pt-br/acesso-a-informacao/concursos) and [organizer announcement](https://www.cebraspe.org.br/cgu-divulga-edital-para-cargos-de-auditor-federal-de-financas-e-controle/) give 4 November as registration close | **Stale active authorization.** Opening/amendment workspaces exist but are queued, while the earlier authorization is still returned as active. A later explicit reopening would need separate evidence. |
| **ALMG 1/2022** | [Official IT-specialty homologation publication](https://diariolegislativo.almg.gov.br/2024/L20240604.pdf); [current concurso page](https://www.almg.gov.br/transparencia/concursos-publicos/editais/edital-1-2022/index.html) has 236 documents and pagination | Historical coverage gap, **not a missing open IT opportunity**. Current appointments and the site's ongoing label do not reopen registration. Reading the first document page cannot certify all 236 documents. |
| **TRF6 first staff concurso** | [Official inventory](https://portal.trf6.jus.br/concursos-2/concursos-servidores/editaisedocumentos/) identifies the July 2025 homologation act | Historical coverage gap, **not a missing open opportunity**. Current locality assignments and appointments are not new concursos. |
| **EMATER-MG 1/2026** | [Organizer page](https://fundep.selecao.net.br/informacoes/71) and [institution news](https://www.mg.gov.br/agricultura/noticias/emater-mg-esta-com-inscricoes-abertas-para-concurso-com-120-vagas) give 30 October as registration close | The 2026 opportunity is stored but absent from the captured active API. Its legacy stored status remains published; it needs lifecycle reconciliation, not insertion as an open concurso. |
| **CEFET-MG DOU 754/2026** | Persisted [DOU publication URL](https://www.in.gov.br/web/dou/-/edital-n-754-de-26-de-outubro-de-2026-740981816) | Found and queued, but eligible IT roles, selection type and current dates were not established. **Unresolved candidate**, not a confirmed missing active opportunity. |
| **TCE-MG 1/2025** | [Official gazette opening](https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf); [organizer landing page](https://www.cebraspe.org.br/concursos/tce_mg_25) | Institution news is selected; no matching opportunity is stored. The organizer page requires JavaScript and its latest complete document set was not verified here. **Latest status unresolved**, not counted as currently open. |

The confirmed active omission is a lower bound from this sample. It is not a claim that IFMG is the only missing concurso. The institution's portal separates ordinary concursos from temporary selections; the audit did not count substitute professors, student selection or generic IT syllabus mentions as eligible new opportunities.

## Where the workflow loses the IFMG candidate

1. **Official discovery succeeded:** the DOU opening URL is already attached to a queued workspace. The organization name is incomplete and the parsed edital identity is absent.
2. **Institution follow-up is missing:** neither the IFMG portal nor the current concurso detail URL appears in the saved source selection. A follow-up registry query found no URL containing `ifmg.edu.br`, so this is an inventory omission, not just an approved source waiting for selection. Exact indexed checks found zero observations and zero workspace documents for those portal URLs; see [the trace receipt](ingestion-v2-phase-four-trace.json).
3. **Metadata parsing has a real defect:** `notice_identifier` returns no identity for a Brazilian thousands-separated edital header and for a dated header with an agency prefix. New tests reproduced three failures before the fix.
4. **Production still uses legacy processing:** v2's bounded admission, ownership and lifecycle workflow is not active. The large legacy link queue must not be mistaken for progress in the newly tested pipeline.
5. **Publication cannot infer missing evidence:** admission, official institution/organizer acquisition, roles, dates and regime still have to complete. Correcting the header parser alone does not publish the missing concurso or establish complete source coverage.

The generic parser fix recognizes a properly grouped Brazilian number and normalizes it to the same canonical identity as its ungrouped spelling. It also accepts the existing bounded agency-prefix syntax for dated headers. Malformed grouping remains unknown. The change adds no location, institution, banca or concurso-specific dispatch.

## Live probes and PDF inspection

The existing bounded crawler transport and declared HTML parser fetched five official directory/document URLs on the bare metal. Final receipt: [ingestion-v2-phase-four-live-results.json](ingestion-v2-phase-four-live-results.json).

```json
{"sources": 5, "transport_successes": 5, "readable_scopes": 5}
```

These cover IFMG's directory, ALMG, TRF6's document list, PBH opportunities and CMBH's directory. Initial probe selectors were unsuitable for four pages; the final manifest uses observed unique content classes. This was a correction to audit inputs, not a deployment of production readers. IFMG's detail page was independently researched and its PDF fetched, but a complete v2 detail-reader recipe was not established here. Every live probe retains `counts_as_covered: false` because readability is not complete enumeration or lifecycle verification.

The actual IFMG opening PDF was fetched through the stable observed institution download link. It is 1,290,671 bytes, SHA-256 `4d731798abbe4dcbc25520921a3487f4bf41f33780225ac43ec3e108e77876ef`, 116 pages. A CPU preview inspected its first five pages and retained only relevant non-personal header/framework passages in [the PDF receipt](ingestion-v2-phase-four-ifmg-pdf.json). No complete PDF extraction is claimed. The temporary CDN signature was removed from the receipt; the original institution link remains available.

## Validation and remaining gate failures

`tools/audit_ingestion_coverage.py` uses the existing PostgreSQL driver, a repeatable read-only transaction, a fifteen-second query deadline and bounded result sets. It does not instantiate a repository that could run migrations. The PostgreSQL integration test verified read-only enforcement, source counts and exclusion of private profile content. An exploratory broad substring query hit its deadline; subsequent publication checks used the existing exact-URL index instead of retrying a full observation scan.

Tests ran from a clean committed snapshot plus only this phase's files, using the existing CPU images and isolated PostgreSQL schemas. No packages were added. Commands and final output:

```sh
python -m unittest test_notice_identifier test_ingestion_admission \
  test_complete_notice_evidence test_ingestion_cgu_canary -q
```

```text
Ran 63 tests in 55.383s

OK
```

```sh
python -m unittest test_ingestion_coverage_audit.CoverageAuditInputTest \
  test_ingestion_coverage_audit.CoverageAuditPostgresTest.test_snapshot_is_read_only_and_omits_private_content -q
```

```text
Ran 2 tests in 2.353s

OK
```

The header correction is implemented and tested locally, **not deployed**. It does not retroactively update production's existing null identities. The snapshot/export tool and receipts are available in Git; they have no browser interface. The original production services remained running, and the isolated database was returned to its prior stopped state after validation.

Production source completeness still fails these gates:

- The complete independent institution/organizer denominator has not been established for the selected scope.
- Five-year enumeration with pagination evidence has not been established across the selected sources; latest legacy windows are often just a week.
- The demonstrated IFMG opportunity has not reached production publication.
- The CGU authorization has not been reconciled with its later edital and closed registration.
- The redesigned workflow is not deployed or activated; this audit did not perform the later controlled-cutover phase.

The strongest alternative considered was restarting every failed or queued legacy job. It was rejected because it would retain the same broad traversal, miss the unsupported header forms again and would not create the missing institution readers or v2 route ownership. No processing-rate or nationwide-completion ETA can be derived from this audit.
