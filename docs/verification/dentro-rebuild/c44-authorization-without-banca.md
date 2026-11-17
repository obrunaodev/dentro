# C4.4 · Receita Federal authorization before a banca was named

**Qualified on the isolated iaia candidate.** MGI issued Portaria/MGI nº 5.505 on **3 July 2026**. It authorized a concurso for **146 positions** in the Secretaria Especial da Receita Federal do Brasil. The complete act and annex name no external examining organization. Article 3 assigns administrative responsibility for conducting the concurso to the beneficiary body. Article 2 makes appointments conditional on a separate authorization. The act was published and took effect on 3 July in DOU edition 123-F, Section 1, extra edition, page 11. [Official issue page](https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?jornal=613&pagina=11&data=03/07/2026&captchafield=firstAccess) · [MGI publication](https://www.gov.br/gestao/pt-br/assuntos/editoria-defeso-eleitoral/publicadas-portarias-que-autorizam-concurso-na-receita-federal-e-no-banco-central)

| Authorized position | Annex total |
|---|---:|
| Analista Tributário da Receita Federal do Brasil | 116 |
| Auditor-Fiscal da Receita Federal do Brasil | 30 |

The native page includes an earlier UFPI selection result and a separate Banco Central authorization for 170 positions. The reader binds the ministry heading and minister's office to the Receita act, checks process 18220.000490/2025-81, and reads both role rows through the total immediately preceding Portaria MGI nº 5.508. The official PDF is 196,290 bytes with SHA-256 `e7c813c2da10a4ec3e22db95fd782d099bcf55059e894138bf7195782e16d7b5`. The normalized complete act and annex have SHA-256 `9dc3957928bbf3fe870e60a2489e07ac94ca88d57d038466868358cb5a470f87`. Both digests bind the reviewed finding about designation. [Retained PDF](evidence/c44-authorization/capture/diary.bin) · [Reviewed policy](../../../rebuild/events/receita_authorization_policy.json)

## What the employer subsequently reported

Receita's 2026 concurso page independently identifies the authorization, its date, the two positions and their respective quantities. Its event-specific index listed notices published on 14, 18 and 28 September and 9 November. The reader retained the full index and followed the two most recent notices. On **28 September 2026**, Receita described revisions to the procurement terms and invited institutions that had already submitted proposals to make adjustments. On **9 November 2026**, it described an internal coordination commission and a working group on examination content. The index and these two notices supplied no external banca designation. The result records the two original statements with their publication dates, a null banca and a null banca route. Current contracting status outside these reviewed sources remains unknown. [Employer event page](https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/servidores/concurso-publico-2026) · [Notice index](https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/servidores/concurso-publico-2026/comunicados-sobre-o-concurso-publico) · [September procurement notice](https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2026/setembro/comunicado-4) · [November governance notice](https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2026/novembro/comunicado)

The national authorization and these notices leave federal vacancy workplaces and eligibility for the selected career group unresolved. The backend operator CLI qualifies this route without creating an active catalog entry. It has no browser interface. The observation covers one authorization and two later notices. Continuous archives, the blind pilot's recall, and counts of unrelated downloads and bytes remain unmeasured.

## Acquisition and storage

One capture on **16 November 2026, 21:21:05–21:21:19 Brasília time** (17 November, 00:21:05–00:21:19 UTC) followed two branches from the frozen federal executive directory.

- The directory linked MGI. Its *Editoria – Defeso Eleitoral* archive linked the next results page, which linked the ministry's authorization announcement. That announcement linked the exact Imprensa Nacional viewer. Its document frame supplied the PDF URL.
- The same directory linked Fazenda. Its Receita link led through *Servidores* to the 2026 concurso page, the four-notice index and both notices. The selected notices must also appear as links in the reviewed index.

The initial archive selector found two destinations with the same label. Acquisition stopped on that branch. The reviewed policy places the selector under the official archive path and still requires one distinct destination. Every descendant URL comes from the bytes of a verified parent. The exact link labels and destinations' permitted subtrees were reviewed for this targeted qualification. This run does not score blind discovery. [Frozen directory roots](../../specs/dentro-rebuild/fixtures/a1-pilot-roots.json) · [Transport receipts for all 14 sources](evidence/c44-authorization/capture/manifest.json)

The successful run retained **13 HTML documents and one PDF, totaling 2,859,493 bytes**. Twelve requests went to www.gov.br and two to pesquisa.in.gov.br. All 14 returned a direct HTTP 200. The reader uses public HTTPS, upgrades the two directory links that advertise HTTP, and reads the legacy viewer frame without running JavaScript. The budgets are 16 graph nodes, 14 requests per host, 3 MiB per response, 8 MiB across the graph and 90 seconds per attempt. A failed, incomplete, ambiguous or substantively changed review produces an unresolved check. A newly dated notice can require a new review even when the older procurement language remains present.

The CLI stores checks in iaia's existing event-route check table, associations in its event-route source table and exact public bytes in its content-addressed institution document table. Imports serialize concurrent reviews for a route. An older observation cannot replace a newer one. A failed observation takes precedence over a conflicting successful one at the same observation time. Each capture attempt has its own timestamps, including a complete source outage. The report reads the latest check under one repeatable-read snapshot and withholds changed policies or lost origin bindings. The original capture/replay and report all returned check `1c799f932124c7bbe6557c3614464c411170d7b46558ae72f60b2b08db3d751d`. [Import](evidence/c44-authorization/import.json) · [Replay](evidence/c44-authorization/replay.json) · [Stored report](evidence/c44-authorization/report.json)

## Reproduction

Run from the repository root. Capture takes a **new** directory under an existing parent and needs no database credentials. The retained manifest's SHA-256 is `4028d26556f3d7e7234227b1c4d2352d1d00019c736f0fe8310821568def182c`. A fresh live capture records its own attempt and source timestamps.

```sh
policy=rebuild/events/receita_authorization_policy.json
evidence=docs/verification/dentro-rebuild/evidence/c44-authorization/capture
python3 -B -m rebuild.events.runner --policy "$policy" --evidence /tmp/dentro-c44-new-capture capture
```

For exact replay, use the retained directory with the existing isolated iaia PostgreSQL 16 candidate. The command uses the pinned local runtime image and the iaia app credential. The normal import was run twice. Both JSON outputs are byte-identical. The report returned `qualified`, 14 observations and zero gaps.

```sh
auth_check() {
  python3 -B -m rebuild.events.run --policy "$policy" --evidence "$evidence" \
    --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password \
    --instance review20261116b "$1"
}
auth_check assess
auth_check import
auth_check import
auth_check report
auth_check verify
```

The focused suite tests source-derived link moves, foreign destinations, unchanged captions pointing elsewhere, content changes after a procurement notice, same-page act isolation, role counts, missing documents, mixed capture dates and an authorization with no follow-up. PostgreSQL tests cover replay, stale failures and successes, separate total outages, withdrawn origins and atomic rollback on content mismatch. All synthetic database changes are rolled back. The image's existing pypdf reader reports its optional fontTools warning when reading the DOU CFF font. Native extraction matched the signed text, exact role rows and annex total. [Complete test output](evidence/c44-authorization/tests.txt)

```text
Ran 13 tests in 10.900s

OK
```

**Strongest alternative considered.** The employer's concurso page alone gives the two counts and identifies the ordinance. It omits the full operative articles and annex, so it cannot establish the scope of the minister's authorization or whether the act itself designated an external banca.

## Independent verification

The reviewer rendered DOU issue 123-F, page 11, and independently extracted its left column. Portaria 5.505 ends after Receita's annex (116 Analista Tributário, 30 Auditor-Fiscal, total 146). Portaria 5.508 starts immediately below it; its 170 Banco Central positions are unrelated. Article 3 assigns administrative responsibility to the authorized body. It does not appoint an external banca. Article 2 mentions homologação as a future condition, not a result already homologated. The rendered page and the retained bytes matched SHA-256 `e7c813c2da10a4ec3e22db95fd782d099bcf55059e894138bf7195782e16d7b5`.

Receita's [procurement terms](https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/servidores/concurso-publico-2026/termo-de-referencia-082_2026.pdf/view) identify UASG 170010 and process **18220.000607/2026-16**. This is the procurement process; the MGI authorization cites a different administrative process. At 21:14 BRT on 16 November, the [federal contracts register for that unit](https://contratos.comprasnet.gov.br/api/contrato/ug/170010) returned **351 active contract records** and none matched the 2026 procurement identifier. A second check of each contract object's description for “concurso” found five unrelated matches, including contract 00022/2022 for an older concurso. This corroborates the dated employer material. The consulted register cannot establish that no internal decision exists or that every award has already been posted. [Counts, response digest and exact search scope](evidence/c44-authorization/independent-contract-check.json).


The reviewer ran the normal inventory commands before and after the import. The example moved from 0/1 (`untested`) to 1/1 (`verified`). The format 2 export still contained the same 5,603 geographic IDs as the archived C4.3 export, as well as the two historical event checks and one new authorization check. Independently rehashing all 14 original bodies in PostgreSQL matched the retained files (2,859,493 bytes). There was no admission or catalog write.

Inventory suite, isolated review database:

```text
Ran 18 tests in 3.333s

OK
```

Previous C4.1/C4.2 suites, separate disposable PostgreSQL 16 restore:

```text
Ran 22 tests in 126.112s

OK
```

The disposable restore initially encountered its pre-created empty public schema. Retaining that empty schema under a different name in the new target allowed the original 34 MB read-only dump to restore transactionally; the earlier suites ran on that target and it was stopped afterward. The source was not dumped twice.

Final authorization suite rerun: `Ran 13 tests in 10.415s`, `OK`. A fresh offline assessment agreed with the persisted proof and the two normal imports returned identical output.

The original 18 drafts matched their starting hashes. Database row fingerprints and container identity, status, start time and restart count were compared before and after the work:

```text
Services: 73 compared; 0 changed; 0 additional containers.
vps: 11 existing tables and 26 original rows preserved. Added rows on existing tables: {}
New tables: {}
iaia: 31 existing tables and 6110 original rows preserved. Added rows on existing tables: {'dentro_iaia_event_route_check': 1, 'dentro_iaia_event_route_source': 14, 'dentro_iaia_institution_document': 14}
New tables: {}
```
