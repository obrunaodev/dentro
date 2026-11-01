# Active discovery and retained concursos

The default API and browser view show authorized concursos, registrations that have not started yet, and registrations that are currently open. Missing registration dates do not establish that an old edital is still actionable. Conflicting dates and interrupted schedules prevent admission until resolved.

Closed registrations disappear from Opportunities. A subscriber retains the record under Followed. Final-result homologation moves a subscriber's record to History. Registration homologation does not finalize a concurso. Detail, official-document and chat access are independent of the default list.

## Persistent contracts

- `contest_candidates`: latest metadata and admission decision per source/listing URL, with first/last source-run references. New metadata can reverse exclusion; this table is not a permanent blacklist or a unique concurso registry.
- `catalog_records`: prepared concurso records, retained beyond the discovery window for saved access. The existing institution/notice identity and alias machinery remains responsible for merging editions.
- `collection_manifests` and existing source/backfill checkpoints: observed resources, date ranges, continuation pages and incomplete collection. Finishing a listing never proves nationwide coverage.
- `registry_sources`, `discovery_targets`, `discovery_attempts`: official directory candidates, institution websites, concurso archives and their archived evidence.

`GET /api/catalog?view=active` applies geography, interests, the five-year discovery limit and current eligibility. `view=followed` and `view=history` require a session and use only that account's saved records, even after geography changes. Existing detail/document routes retain access to prepared records. The browser provides all three views.

## Metadata before expansion

Structured readers can map `notice_id` and `status_text` into `contest_metadata`, or map an existing object with those keys. An explicit current status such as `Inscrições encerradas` or `Resultado final homologado` suppresses expansion. A publication headline alone cannot establish current concurso status. Unknown metadata proceeds to inspection; generic Analista/Técnico titles remain candidates.

For HTML details, expansion stops only when the heading and body identify one edital and lifecycle evidence establishes closure or interruption. Multi-concurso archive pages are not treated as a single closed concurso. The inspected page and decision remain stored. Deferred link scans obey the same decision. Followed concursos continue collecting ongoing documents until final homologation; subscribed historical traversal has its own source role.

PDF-only Diários still require issue downloads. Essential opening PDFs still require the existing extraction validation: this change does not claim that an incompletely read primary edital is fully understood. Supplementary-document completion remains separate from catalog eligibility.

## Official institution inventory

Directory readers are configured in the database-owned discovery policy, initially seeded from `backend/reference_data/discovery_policy.json`. Application code contains no named institution or location dispatch.

Initial directory definitions:

- Federal executive directory: https://www.gov.br/pt-br/orgaos-do-governo
- MG budget institution directory: https://www.fazenda.mg.gov.br/tesouro-estadual/contadoria-geral/contadoria_geral/relacao_orgaos_entidades_cnpj/
- Federal judiciary directory: https://www.cnj.jus.br/tribunais/

The judiciary directory resolves its intermediate court pages in bounded batches. Its checkpoint retains completed detail URLs; failed or remaining pages resume later. Each resolved official website requires a literal acronym match and retains its directory evidence. Candidates still pass the existing authority agent and reader validation before activation.

Institution discovery now searches concurso archives alongside Diários and follows explicitly identified subordinate-institution directory pages. Already-known candidates do not consume the new-candidate quota, so later institutions can be discovered in subsequent batches.

The federal executive page is not a complete list of indirect administration. Additional jurisdiction directories and readers remain necessary for nationwide completeness. JavaScript-only sites, unavailable archives and missing directory websites remain explicit coverage gaps; the crawler cannot establish that an unpublished or unavailable document does not exist.

## Rollout and alternative

Use the existing PostgreSQL queue and CPU discovery/download workers. No dependency, NVIDIA runtime, GPU clock or unrelated service change is required. Apply the additive candidate table before updating consumers. Run discovery initialization once to import the versioned policy additions, then update affected CPU workers and the API. Preserve existing checkpoints and files.

Rollback uses the previous runtime image and release; additive tables and candidate evidence can remain. No archive, source run or original document is deleted by this rollout.

The strongest alternative was downloading all five years before filtering. It was rejected because it spends extraction resources on known closed concursos and cannot compensate for missing institution inventories.

## Verification

Isolated runtime checks reported:

```text
Ran 177 tests in 51.491s
OK (skipped=16)

Ran 236 tests in 4.550s
OK
```

The collector run excludes the pre-existing fake HTTP response test that lacks `.status`, and local SSH-tunnel tests that require the Mac checkout. Three API deadline/window boundary tests passed separately. Frontend: 42 tests passed; TypeScript and production build passed. A separate PostgreSQL container verified candidate upserts, reopening and subscriber origin lookup without touching production data.

Live directory reads observed 40 federal executive entries, 58 linked MG institutions and 62 federal judiciary entries. STF, STJ and STM detail pages resolved to their literal official websites. These counts describe those directories, not complete national or selected-region coverage.

Candidate decision updates also compare the original source-check timestamp. A delayed processing run cannot replace a newer official status merely because it received a higher run ID. This guard passed six inventory tests and a separate PostgreSQL stale-update check.

Institution and directory research uses `institution_discovery` jobs consumed by `inventory-worker` (one CPU, 512 MiB, concurrency one). Nationwide locality discovery keeps its existing consumer. This prevents the queue's old-job fairness rule from putting new institutional research behind thousands of municipality jobs. Existing locality-queue institutional jobs hand off without fetching again. Queue routing and associated discovery tests passed: `Ran 35 tests ... OK`.

Directory candidates reuse the existing registry ID when a website was already known. Inventory checkpoint version 2 refreshes older candidate-ID lists once while preserving the original discovery attempt history. The directory regression group passed 23 tests.
