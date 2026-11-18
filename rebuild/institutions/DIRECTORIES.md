# C1.3: reconcile scoped institutional directories

The iaia command reads the named rows of one official listing at a time. It compares the families found there with [reviewed expectations](directories.json) and retains what the page actually showed. The result is available through the CLI and PostgreSQL. There is no browser, HTTP API or VPS consumer.

| Scope key | Public listing and boundary | Observed in the initial checks |
| --- | --- | --- |
| `bh-structure` | [PBH government structure](https://prefeitura.pbh.gov.br/estrutura-de-governo), all rows in the six main organizational panels | 48 rows; 2 foundations and 9 companies/autarchies combined |
| `mg-structure` | [Minas Gerais government structure](https://www.mg.gov.br/estrutura-governamental), all grouped record rows in the government structure view | 96 rows in 12 groups; the Legislature group contains both the assembly and the accounts court |
| `interlegis-federal-examples` | [Senate Interlegis guide](https://www12.senado.leg.br/interlegis/produtos/o-legislativo-na-internet), named, linked examples under “Quem pode usar o .leg?” | The Senate, Chamber of Deputies and federal accounts court are today’s three examples. The national guide accepts different government levels; its historical scope key does not imply federal ownership. |
| `siorg-federal-executive` | [Federal executive organizational registry](https://estruturaorganizacional.dados.gov.br/doc/orgao-entidade.json), current SIORG organs and entities whose sphere and branch are Federal and Executive | 266 rows in the November 18, 2026 check, with native SIORG institution URIs |
| `cnj-federal-regional-courts` | [CNJ tribunal directory](https://www.cnj.jus.br/poder-judiciario/tribunais/), only the “Tribunais Regionais Federais” section | Six regional federal court profiles; neighboring sections are outside this comparison |

The first four source checks recorded 153 memberships, including internal units and an office. A provider-scoped membership can describe a unit or an organization and carries its source identity. Counts are derived, not hard-coded acceptance thresholds. Neither the URLs nor the named categories establish workplace, publisher authority, legal competence, publication coverage or completeness of the national or pilot institution inventories.

## Run and inspect

Use PostgreSQL 16 on the existing isolated iaia network, its owner-only application password file and the existing pinned image. Apply iaia migrations 0012–0015 through the [migration runner](../migrations/README.md). C1.1 supplies the state/municipal geography references; C1.2 supplies the shared exact-byte table and supplementary bootstrap evidence.

```sh
python3 rebuild/migrations/run.py --namespace iaia --password-file "$IAIA_APP_PASSWORD_FILE"
python3 rebuild/institutions/directories.py --scope bh-structure --password-file "$IAIA_APP_PASSWORD_FILE" --capture-to /tmp/bh-directory-first.json
python3 rebuild/institutions/directories.py --scope bh-structure --password-file "$IAIA_APP_PASSWORD_FILE" --snapshot /tmp/bh-directory-first.json
python3 rebuild/institutions/directories.py --password-file "$IAIA_APP_PASSWORD_FILE" --report
python3 rebuild/institutions/directories.py --password-file "$IAIA_APP_PASSWORD_FILE" --scope bh-structure --report --members --history 10
```

Use a different new destination for another fresh capture. Omitting both capture options fetches the live source and retains its bytes in PostgreSQL. A snapshot is an operator-controlled replay input; its digest proves byte integrity, not authenticity. Replay requires the same checked-in scope policy. Prior revisions and exact evidence are retained after policy changes. Reports read one consistent database snapshot; `--history` accepts at most 100 receipts per scope. `--members` returns each row’s name, native URI, identity, source group, observed families, and available bootstrap evidence.

Each host acquisition uses one reviewed HTTPS origin, validated public DNS/TLS, no redirect or follow-up link visits, a 3 MiB response limit and a 30-second read deadline. The normal runner also has a 45-second subprocess limit for DNS/transport stalls. A timed-out staging file is never published as a capture. A failed origin, hard timeout or unrecognized page yields an `unresolved` receipt and command exit 2 when the database is available. Invalid configuration, corrupt bytes and a conflicting stale import are rejected without a success receipt. The one-off worker uses only the iaia credential, a read-only filesystem, one CPU, 384 MiB and a 120-second process timeout.

## Read gaps without inferring national coverage

`latest_attempt` describes the most recent source retrieval, with its URL, check ID, UTC interval, outcome, reason and available evidence hash. `last_observed` identifies the last accepted listing. A later failure makes the scope and its compared families unresolved; previous rows and counts remain available as last-known evidence. An older/equal-time replay cannot clear a failure. A newly configured scope stays unchecked until actually read. A changed policy exposes its requested families as pending until checked; historical families remain separately visible. Rules judged outside scope or structurally inapplicable remain explicit.

| Family state | Meaning and operator use |
| --- | --- |
| `observed_in_listing` | At least one identifiable row in this exact accepted source block. The count is a lower bound when other rows have unresolved subtypes. |
| `missing_from_listing` | No matching class was identifiable in the inspected listing and no known ambiguous subtype could fill it. Seek independent evidence; do not delete an institution or assert that none exists. |
| `unresolved_classification` | An ambiguous row could satisfy the family; the operator needs fuller classification evidence. |
| `unassessed` | This scope was not used to test that category. |
| `inapplicable` | A specific structural rule applies. For example, municipal judiciary is not a municipal government institution under [Constitution art. 92](https://www2.camara.leg.br/legin/fed/consti/1988/constituicao-1988-5-outubro-1988-322142-normaatualizada-pl.html); state courts can serve a locality. This says nothing about municipal accounts-court oversight. |

PBH's listing includes a “Prefeito” office and executive units. The Prefeitura itself is absent as a listed organizational member: its separate C1.2 record is website branding only. Câmara Municipal is also absent from that executive listing, even though a separate first-party C1.2 record identifies the Câmara. Both independent records appear in `comparison_seeds` with their original discovery status and snapshot. Neither fills an absent directory row. PBH's mixed companies/autarchies category supports the broad indirect-employer family without proving every row’s precise subtype. A row without a reviewed company label contributes uncertainty to the company count. The Minas Gerais portal groups its assembly and accounts court together; the row name and group together distinguish the two. No constitutional power or branch is assigned from that heading alone.

Only the inspected section is compared. A missing/renamed expected group, duplicate native URI, missing row link, ambiguous marker, pagination signal or malformed source block is unresolved, never an empty completed listing. An empty SIORG response is unresolved, as are an unfinished ticket and a returned service error. Even a well-formed source can omit rows upstream. A previously observed URI that drops out of a newer accepted listing stays in historical evidence and appears under `absent_since_prior_observation` with its last name, revision and retrieval date. This compares only checks made under the same policy. Reports return at most 100 absent identities per scope in stable ID order and set `omissions_truncated` if more remain; all historical revisions can still be read in SQL. Returning URIs become observed again; no retirement, legal alias or automatic cross-provider merge follows.

## Evidence, identity and transactions

* `dentro_iaia_directory_revision` records a scoped material version: the reviewed policy, geography when applicable, and a digest over the policy and normalized sorted rows.
* `dentro_iaia_directory_member` stores the rows in that version. Their `institution_id` uses C1.2's provider/native SHA-256 rule; it is a provider-scoped discovery identity, not a claim of legal equivalence. Labels, shared domains or punctuation changes in names do not merge records.
* `dentro_iaia_directory_check` records each completed attempt, independently of changes to the member set. Its foreign keys reference the accepted revision when available and the exact shared `dentro_iaia_institution_document` bytes when acquired. URL, retrieval interval, response metadata, digest and failure reason are traceable from the receipt. Raw bytes are not copied into every member or check.
* Reconciliation holds a per-scope transaction lock. Exact bytes, any new revision and memberships, and the receipt commit together. Material changes require a capture starting after the latest retrieval for that scope; another provider's timestamps cannot block it. A repeated material version appends a check and reuses the original member rows. Source reordering or HTML template churn alone does not rewrite membership. A newly reviewed policy is a new revision even when membership is unchanged.

For an older check, the joins below recover the named scope, body and normalized members. Bind the chosen check ID in place of `$1` through a parameterized SQL client:

```sql
SELECT c.check_id, c.scope_key, c.outcome, c.metadata, c.started_at, c.retrieved_at,
       c.issue, c.document_digest, d.raw_body
FROM public.dentro_iaia_directory_check c
LEFT JOIN public.dentro_iaia_institution_document d ON d.document_digest = c.document_digest
WHERE c.check_id = $1;

SELECT r.policy, m.institution_id, m.native_id, m.name, m.source_group, m.families
FROM public.dentro_iaia_directory_check c
JOIN public.dentro_iaia_directory_revision r ON r.revision = c.revision
JOIN public.dentro_iaia_directory_member m ON m.revision = r.revision
WHERE c.check_id = $1 ORDER BY m.institution_id;
```

The [C1.2 bootstrap](README.md) remains an independent input: its importer can still run its entire managed cohort and does not overwrite directory rows. PBH records with identical provider+native IDs can refer directly to existing C1.2 seeds. A CNJ profile URI and a numeric native WordPress identity use different namespaces. The report exposes a separate reference only when the retained C1.2 directory membership proof points from this same listing URL to this exact primary profile and identifies a unique seed (e.g. TRF6). This does not rewrite either ID. Different namespaces with similar names remain distinct.

The main alternative was updating one global institution table with each provider refresh. Its omission guard protects the original bootstrap cohort; relaxing it would conflate a provider's narrower membership, office listings and a separate source’s entity assertions. Scoped immutable revisions preserve both without retiring institutions when a directory changes.

## Verification

```sh
python3 -B -m unittest discover -s rebuild/institutions -p 'test_*.py' -v
python3 rebuild/institutions/directories.py --password-file "$IAIA_APP_PASSWORD_FILE" --verify
```

The real PostgreSQL suite uses artificial scopes and a rollback-only transaction. It checks interleaved source dates, stale/overlapping changes, rename identity, removal/reappearance, same-content row versions, failure and replay ordering, changed-policy boundaries and a late check failure after evidence writes. It compares all public-table row versions before and after. No other authority, service configuration or GPU is involved.
