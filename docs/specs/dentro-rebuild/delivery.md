# Within-phase ownership and release ledger

**Current status:** Phases A and B are accepted locally. B2.1's [synthetic delivery](../../verification/dentro-rebuild/b21-synthetic-catalog-verification.md), B2.2's [committed lost-ACK replay](../../verification/dentro-rebuild/b22-lost-ack-verification.md) and B2.3's [withdrawal/older-arrival drill](../../verification/dentro-rebuild/b23-withdrawal-verification.md) passed independent verification. The catalog at http://127.0.0.1:18123 correctly contains zero current cards; the synthetic concurso remains withdrawn at revision 4 after an older revision arrived as transport sequence 5. Original history and receipts are preserved. The B1 shell remains at port 18122. B3.1's [pinned storage and authorized uploads](../../verification/dentro-rebuild/b31-storage-verification.md), B3.2's [interrupted uploads](../../verification/dentro-rebuild/b32-interrupted-upload-verification.md) and B3.3's [independent encrypted logical restore](../../verification/dentro-rebuild/b33-storage-restore-verification.md) passed independent verification. B3.3 recovered all 18 retained fixture objects with hashes, supported metadata and access scopes verified. These are isolated local candidates, with no actual VPS or iaia deployment or production recovery approval.

**C1.1:** [IBGE geography sync](../../verification/dentro-rebuild/c11-ibge-geography-verification.md) is verified in isolation. Two requested imports and an independent third preserve all 5603 stable territory IDs, including DF. Source qualification and coverage remain C2–C4 work. No browser or VPS geography consumer is implemented.

**C1.2:** [Institutional seeds](../../verification/dentro-rebuild/c12-institution-seeds-verification.md) are verified in isolation: ten unqualified institution records and one website-owner candidate, with nine official evidence sources. Stable provider identities, evidence links, repeat imports and rollback checks passed. The full bootstrap importer runs independently of directory refreshes and has no browser/API consumer.

**C1.3:** [Directory reconciliation](../../verification/dentro-rebuild/c13-directory-reconciliation.md) is accepted on the isolated iaia PostgreSQL candidate. Astra Ultra implemented the card and a separate Astra Ultra reviewer independently matched all 153 listed entries across four official source sections. The operator CLI displays missing types, ambiguous classifications and unassessed or inapplicable families per directory. Fresh repeat imports created zero new membership revisions. A failed check keeps the last evidence available with its historical status. C1 is complete for this bounded pilot. Publisher relationships, acquisition readers and wider coverage remain C2–C4 work.

**C2.1 implementation:** [TRF6-to-DOU data and database integration](../../verification/dentro-rebuild/c21-database-integration.md) records one reviewed administrative publisher relationship and one exact DOU issue/page qualification. The implementation and rollback-only checks are single-worker work; independent Astra review and acceptance are deferred. No date-range reader coverage, broad directory completeness, live service, API or browser interface is claimed.

**C2.2 implementation:** [Shared Belo Horizonte DOM publisher evidence](../../verification/dentro-rebuild/c22-shared-municipal-publisher.md) retains official act records for SMFA and CMBH and verifies one shared publisher across two issuer powers. Exact act and issue/page evidence is stored for CMBH (edition 7803, page 55) and SMFA (edition 7807, page 11). SMFA has a C1.3 directory anchor. CMBH has an independent C1.2 institutional seed and remains absent from the executive roster. Continuous publication coverage remains unqualified.

**C3.1 implementation:** [Complete-page cursor verification](../../verification/dentro-rebuild/c31-complete-page-cursor.md) records atomic page, item and cursor persistence on isolated PostgreSQL. Seven regression tests and the interrupted CLI replay passed, including lost acknowledgment, late SQL failure and competing workers. The supported DOM date response is tested from retained official bytes. Live discovery coverage and independent acceptance remain pending. C3.2 and C3.3 have their own isolated verification receipts below.

**C3.2 implementation:** [Overlapping-date verification](../../verification/dentro-rebuild/c32-overlapping-dates.md) covers bounded daily windows and durable edition-version deduplication. Ten tests on isolated PostgreSQL verify a late extra edition, interrupted overlap, unchanged checks and source isolation. Live polling and extraction scheduling remain unimplemented. C3.3 route recovery has its own isolated verification receipt below.

**C3.3 implementation:** [Verified route recovery](../../verification/dentro-rebuild/c33-route-recovery.md) preserves immutable authority configuration and historical routes, verifies replacement links and reader capability, and fences stale work. Sixteen tests and a normal CLI fixture passed on isolated PostgreSQL. URL moves are simulated. Actual publisher moves and independent release acceptance remain unverified.

**C4.1 implementation:** [Historical event-specific route](../../verification/dentro-rebuild/c41-event-route.md) retains nine exact official sources for TRF6’s first staff concurso, including matching opening edital 1 dated 10 October 2024 from DOU, órgão and Cebraspe. Cross-domain authority, scoped event identity and bounded native/API reading are recorded separately. Homologation edital 14 has a disclosed one-day caption discrepancy between DOU and banca, so exact homologation mirror/date equivalence is withheld. The route qualifies historical consultation only. Active admission, continuous coverage and browser fallback remain unverified.

**C4.2 implementation:** [JavaScript-only attachment qualification](../../verification/dentro-rebuild/c42-javascript-attachment.md) proves the unchanged initial HTML has no anchor links and follows its reviewed shipped-script/public-API construction to one exact official opening PDF. Native issuer, first-concurso scope, edital 1 and 10 October 2024 match the independent C4.1 sources. Twenty-two integrated tests and normal import/replay/report passed on isolated PostgreSQL. The reader pins the reviewed HTML and script, rejects unsupported changes, and discloses that no JavaScript or browser rendering ran. Active admission, continuous coverage, the other 23 listed attachments, C4.3 reporting and independent acceptance remain outside this card.


**C4.3 implementation:** The [national inventory and pilot report](../../verification/dentro-rebuild/c43-inventory.md) exports all 5,603 IBGE territories, 11 bootstrap records and 153 current directory memberships. Three issuer keys have act-specific publisher proof. One UF and one ordinary municipality have a current directly scoped directory. Fifteen isolated PostgreSQL regressions passed, and the complete export was checked against the stored geographic IDs. The national employer denominator, continuous pilot reader ranges, missed items and unrelated downloads remain unknown. The archived report predates the authorization verification below.

**C4 authorization without a banca:** [Receita Federal verification](../../verification/dentro-rebuild/c44-authorization-without-banca.md) traced the federal directory to both the published MGI authorization and Receita's concurso notices. Portaria 5.505 authorized 146 posts on 3 July 2026. The reviewed notices through 9 November identify procurement activity and internal governance; they do not name an external banca. The isolated inventory now reports 1/1 for this example, with a distinct proof record. This proves neither IT eligibility nor a federal vacancy in MG or DF. No active catalog admission, API, browser or production deployment is claimed.


## Decision and delivery roles

| Role | Mandate |
|---|---|
| Bruno | Approves the build baseline and material product changes. Explicit approval required **before each Astra High invocation**, new package under the project dependency rule, live cutover or destructive data retirement. An earlier approval for a different task does not carry forward. |
| Astra High, lead engineer | Use for a named high-impact unresolved design decision after describing the question, evidence and expected deliverable. Existing architecture review can proceed with Astra Low. |
| Astra Low, architect | Can be invoked by Sol High without separate approval for a bounded challenge. Read interfaces and attempt to break an invariant. Return a counterexample, a recommended decision and a test. |
| Sol 6.1 High, delivery manager | Own this ledger, contract versions, sequencing, engineering handoffs and independent evidence review. Mark a card and phase accepted only after independently examining the result. Track corrections until verified. Escalate a material change to the agreed contract. |
| Sol 6.1 Low, developer | Own one end-to-end card in an isolated branch/worktree through tests and corrections. Same developer keeps adjacent cards involving the same state, schema or failure. Two concurrent developers maximum in the pilot. Sol Low is the minimum model. |
| QA and defensive security | Assign to an independent Sol reviewer at sensitive boundaries. Sol High owns final approval. Test with a second user, expired credentials, hostile documents and lost connections through normal entry points. Implementation author cannot sign their own gate. |

## How to dispatch a card

1. Sol reads the preceding receipt and assigns a matching ready card. Name its developer, acceptance examples, allowed modules/schema, interface revision, test environment, time budget, exclusions and rollback boundary. Open issues have one owner.
2. Developer uses focused inputs and an isolated PG/fixture. Freeze interface and fixture before parallel work. Use 30–45 minutes maximum per work block, including verification. Check any process with no visible progress at 10 minutes. One diagnosed retry is reasonable; repeat of the same failure requires an evidence handoff to Sol before another attempt.
3. Developer commits one logical change with Conventional Commits; submits the diff, revision and reproducible evidence. Evidence includes actual command/output or browser steps, fixture IDs, data invariants, elapsed time, environment, failures/skips and residual uncertainty. No sensitive content in receipts. Keep token use and rework visible when model usage is available.
4. Sol compares the diff to the card, reruns the critical case independently and evaluates the real caller or visible outcome. Mark **verified in isolation**, **returned for correction**, or **blocked**. A blocker must name the failed assertion, evidence, next experiment and owner. A timeout preserves completed work; completion requires the original acceptance conditions.
5. To close a phase, Sol runs the integrated gate below, appends the receipt and identifies the next ready card. Maintain distinct **implemented**, **verified in isolation**, **verified on production copy**, **deployed** and **observed live** fields when applicable. A test stub, mock-only run, documentation review or source HTTP 200 cannot stand in for a release result.

## Phase gates and current dispatch ledger

The default sequence is A → B → C → D → E → F → G → H → I. Only the scheduling exceptions below permit earlier isolated work. All predecessor gates must pass before the successor phase can be accepted. The task list is the source of card scope; this table is the manager’s release checklist.

| Phase and cards | Sol High must independently demonstrate | Current verdict |
|---|---|---|
| A · A1–A2 · baseline | Freeze the blind answer key and walk selection/closure, linked evidence, ownership and outage against the design. Resolve incompatible requirements before coding interfaces. | Baseline design accepted. A1–A2.3 examples verified in isolation. Actual private inventory, source qualification and implementation proofs retain their later gates. |
| B · B1–B3 · foundation | Two isolated DBs; browser reads one published synthetic item; redelivery, withdrawal and restore demonstrated. Real object bytes survive restore. | Complete in isolation. B1–B3 verified locally; all 18 retained storage objects recovered with exact bytes, supported metadata and access checks. Production/off-host recovery remains H3/I work. |
| C · C1–C4 · coverage | Directory-only discovery proves institution/Diário/banca scope and reader period. Distinguish a truly empty listing from a broken, partial or irrelevant one. | Open. C1 accepted locally. C2 has three act-specific issuer proofs, C3 has isolated listing drills, and C4 has a historical route, one script-derived attachment, a national inventory report and one dated authorization without a named banca. Continuous pilot reader coverage, blind acquisition measurements and independent phase acceptance remain pending. |
| D · D1–D4 · extraction | Replay a mixed PDF plus image and interrupted worker. Correct table row and rejected model candidate; only unresolved units escalate. No duplicate current facts. | Unstarted |
| E · E1–E3 · catalog decisions | Integrate identity, careers, scope and lifecycle against A1. Exercise new annex, scoped homologação, suspected amended fact, reopening and late revision. | Unstarted |
| F · F1–F5 · private use and web | Use two browsers. Check registration state, outcomes of four concurrent slot requests for one user, privacy, on-demand retrieval and cleanup while disconnected. | Unstarted |
| G · G1–G2 · specialist consultation | Run citation/groundedness cases through browser and tools, including attempted cross-account retrieval and source withdrawal. Preserve verifiable remaining fields. | Unstarted |
| H · H1–H3 · release qualification | Run isolated full workflow, hostile cases, VPS load and loss/recovery. Review live-source comparison separately from synthetic failure injection. No cutover with an owner mismatch, incorrect closed status, unexplained miss in a qualified sample or unproved restore. | Unstarted |
| I · I1–I2 · deployment | Approved window, private migration and final delta, one cohort, reachable app, rollback readiness and two recorded daily checks. Release sign-off lists actual verified geography and gaps. | Unstarted |
| J · J1–J5 · subsequent releases | Close each extension independently using history, private performance, consent or onboarding examples from its card. Schedule after pilot review. | Deferred |

**Ownership and parallelism.** Keep one owner for C1–C4 registry/reader semantics, one for D1–D4 extraction semantics, and continuity for E1–E3 and F3 retention. A second developer can build F1 in a separate app schema after A and B, while registry/extraction work continues. F2 may prepare UI using the approved E3 contract and frozen HTTP fixtures while E3 is being implemented; acceptance needs the real backend. B3 storage qualification may run alongside B2 once B1 passes. Separate schemas, worktrees, sample copies and storage prefixes. Concurrent changes to the same migration sequence, publication protocol or retention fence need one owner. Sol integrates and runs both together. QA may inspect fixtures independently but cannot approve an integration that has not run.

**Engineering standard.** Keep public functions documented and comments focused on non-obvious invariants. Keep functions cohesive, with ~40 lines prompting review. Avoid layers that merely pass fields through. Regression tests accompany logic changes. Proposed lint/type tools require approval if new dependencies. Freeze API/event versions with schema compatibility tests; CI should run real PostgreSQL, SDK/storage integration, type/lint checks and browser acceptance for changed surfaces. No live services used for development verification.

## Receipt format

For each card append one small row to the working ledger, linking larger sanitized logs if needed:

`Card | owner | commit/build | fixture/host | expected result | actual command/result | independent Sol rerun | verdict | residual issue/owner`

Phase receipts include predecessor sign-offs, actual browser/API/DB results as applicable, resource measurements, release/environment identity and decision (continue, correct, hold, rollback). Each handoff states the exact next card or blocker so a new context can resume without repeating completed tests. The manager role is executed in an active work session; this document does not create a background automation.

## Dispatchable children

Every slash-separated item below is an individual card. Its ID is the parent plus its ordinal (e.g. D3.2). The output after the arrow is its acceptance target. By default child 1 requires the parent prerequisites, child n requires the previous child; the scheduling exceptions above apply only with frozen contracts. Parent acceptance also requires the full outcome in the project plan. Each child gets its own ≤45-minute active budget, developer, allowed paths, environment and independent receipt. Split an oversized child into numbered grandchildren **before** authorizing edits. Sol can budget a smaller fixture or retain a checkpoint; it cannot silently narrow a parent gate.

| Parent | Ordered children (action → observable result) |
|---|---|
| A1 | Freeze source roots and bounded dates → versioned fixture manifest / label one geography per child (A1.2a federal, .2b MG, .2c BH) → hidden answers with evidence / freeze negative, unresolved and historical cases → deterministic scoring outside discovery. |
| A2 | Assign data owners → account and public data inventory / version transfer contracts → replay and deletion traces / reconcile cutoff and preservation rules → approved boundary examples. |
| B1 | Boot private PG namespaces → distinct credentials / create minimal app/web shell → browser health and config isolation / rehearse migrations → twice-run counts and invalid DSN rejection. |
| B2 | Deliver one synthetic revision → one visible item / resend after lost acknowledgment → one item / replay stale update after withdrawal → zero active items. |
| B3 | Pin storage build → two authorized fixture uploads / break stream → no ready partial file / restore on clean target → both hashes and scope verified. |
| C1 | Sync geography twice → stable IDs and DF / import institutional seeds → traceable issuer records / reconcile directories → missing institution types visible. |
| C2 | Verify tribunal from directory → act and publication proof / qualify shared municipal publisher → separate issuer coverage and checked period. |
| C3 | Persist complete-page cursor → interrupted run resumes / test overlapping date range → backdated extra edition appears / verify moved route → historical alias retained. |
| C4 | Qualify one event route including external banca → provenance chain / qualify JS-only path → one verified attachment / produce nationwide inventory and pilot qualification report → expected, observed and unresolved denominators explicit. |
| D1 | Hash and store official bytes → mirror paths coalesce / observe changed URL content → two versions and intact origins. |
| D2 | Claim and checkpoint one native page → committed span / expire lease and resume → stale result rejected / assemble pages → persisted order despite reversed completion. |
| D3 | Recover a digital table → correct salary row / recover a scan → verified text / join split header → scoped cross-page proof / replay mixed edition → no additional accepted rows. |
| D4 | Detect unresolved relevant crop → bounded deterministic exhaustion / exercise Qwen fallback → candidate or explicit wait / review a disputed field → cited human decision / ingest independent correction → one review case resolves. |
| E1 | Identify two acts in shared file → correct edition links / match mirrored edital → stable ID / reverse ambiguous merge/split → private anchor preserved. |
| E2 | Evaluate lifecycle fixtures → registration, scoped closure and reopening / evaluate overlapping career/workplace matrix → eight group outcomes, negatives and unknowns / resolve late specialty annex → only affected offerings reclassified. |
| E3 | Publish one current fact → catalog revision / withdraw suspected stale fact → old value unavailable / recover missing revision → reconciled projection. |
| F1 | Create private sessions → login/logout/expiry denial / persist preferences → second account isolation and input caps / enforce environment guard → public build rejects development login. |
| F2 | Implement catalog/filters → distinct paged results per account / detail and timeline → ordering and source links / manual refresh → coalesced pending status / inspect mobile and keyboard interaction → stable page focus and no reload loop. |
| F3 | Enforce slots → fourth concurrent activation denied / close registrations → still listed, new enrollment denied, earlier workspace retained / deliver final scoped homologação out of order → retention fence holds / perform history fetch → available/missing components reported. |
| F4 | Issue owner transfer capability → bounded permitted upload / reject interrupted or forged completion → pending/failed state / index and delete owner fixture → other owner and public copy preserved. |
| F5 | Revoke user and retention grants → sessions and cached tokens denied / interrupt erasure on iaia → idempotent completion after reconnect / restore isolated backup → erasure marker prevents resurrection. |
| G1 | Retrieve public facts by scope → cited verified passages / retrieve private passages → second user denied / expose scoped MCP tools → hostile document cannot expand access. |
| G2 | Stream a short grounded answer → real browser citation / switch role/contest → correct workspace context / replay withdrawn evidence or timeout → no fabricated current answer, healthy catalog. |
| H1 | Run blind acquisition per pilot scope (H1.1a federal, .1b MG, .1c BH) → independently scored misses/extras / replay amended and unchanged rounds → no incorrect active facts or duplicated heavy work. |
| H2 | Measure 1 GiB baseline and loaded paging → recorded budgets / saturate and partition → bounded queues and working reads / rotate and revoke service credentials → unauthorized stale token rejected / exercise security and operator cases → recorded outcomes and redacted logs. |
| H3 | Time a representative private export → measured resource envelope / restore consistent copy → owner, digest and reference reconciliation / roll back after new private write → new data preserved. |
| I1 | Verify release window and restore points → explicit release decision / drain, reconcile and switch → one writer / run user smoke tests → accept or recover under the rehearsed bound. |
| I2 | Observe daily run 1 → receipt / observe daily run 2 → receipt / decide expansion → coverage and budget verdict. |
| J1–J5 | Dispatch each later release only after its prerequisites and a signed slice breakdown. First children: J1.1 pair one exam and answer key; J2.1 qualify one comparable exam; J3.1 import a question-only private fixture; J4.1 compute and verify one subject score; J5.1 preview one geography/interest suggestion. Subsequent children must close each parent’s published acceptance. |

**Elapsed-time exceptions.** Long observations and copies have measured size, time budget, durable checkpoints and an owner. I1 cannot start unless its reserved live window fits switch and recovery. If needed request a larger window based on rehearsal. I2 takes at least two independent daily executions. Record each observation session separately; the 45-minute limit covers active work. Keep the live gate pending until both cycles occur.

## Planning review receipt · 2026-11-16

Astra Low challenged selection/cleanup ordering, access during a partition, upload capabilities, out-of-order catalog withdrawals, shared-gazette cursors and host budgets. These cases are captured in the architecture and corresponding acceptance cards. No Astra High invocation was needed.

Sol 6.1 High independently reviewed all three documents. The first review returned the packet for corrections to the registration/homologação distinction, work sizing, missing admission fixtures, account deletion, credentials and national coverage reporting. After the corrections, the manager re-read the packet and issued the planning verdict **ready for Bruno’s planning review**. All implementation gates remain open. On Bruno’s approval, the first assignment is A1.1 (freeze source roots and dates); Sol must verify the resulting receipt before accepting it.

## A1.1 receipt · 2026-11-16 · verified in isolation

**Artifact.** [Pilot roots v1.0.0](fixtures/a1-pilot-roots.json), SHA-256 `cbae41bc480576bd55cd34b8766596bb7d6bc8557facd3ff31dee2761b86d011`. Freeze applies to this manifest and calendar bounds. Historical editions and directory response bodies were not snapshotted. Changes require a new fixture revision and separate results.

**Decision.** Use the same last completed ISO week for all three scopes: official publications from 9 through 15 November 2026, São Paulo calendar time, with the upper bound excluded at 00:00 on 16 November. Federal candidates require evidence of MG or DF workplaces. State MG and municipal BH are separate jurisdictions. The operational four-year acquisition lookback is independent of the seven-day scoring window. Unknowable, partial or blocked routes cannot produce a verified negative. No expected concurso URLs or answer labels entered the discovery inputs.

**Developer and review.** Sol 6.1 Low created the manifest using public read-only requests. A correction added a neutral TCE-MG oversight directory and identified the MG gazette shell explicitly. Sol 6.1 High independently checked the final bytes, geographical IDs, bounds, blindness and every seed. Its final fetch returned 12 HTTP 200 and two HTTP 403 (PBH homepage and BH DOM); it also inspected the TCE directory and the first-party DOU service link. The direct DOU target separately failed with curl exit 92 and no HTTP response. Jornal Minas Gerais returned an application shell. These are observations about access from this run; edition coverage and historical readers still require qualification. No service was started, queried on iaia or changed.

**Integrity replay.** From the repository root, use `shasum -a 256 docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json` and `python3 -m json.tool docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json` to verify the frozen bytes and JSON syntax. Structural/date checks during review returned: `PASS: 14 unique HTTPS roots with evidence; seven-day ISO week and four-year policy independently checked in local time and UTC.` The file checksum identifies the precise revision the reviewer inspected.

**Handoff.** A1.1 accepted within its 45-minute cap. Next ready assignment is A1.2a, independent federal labelling for this exact week. Preserve the frozen seeds even if no positive match can be established. Report inaccessible periods separately and keep expected documents outside the discovery input.

## A1.2a receipt · 2026-11-16 · bounded federal answer key verified in isolation

**Scope and isolation.** The [evaluation-only federal answer key](../../verification/dentro-rebuild/answer-key/a1-federal-20261109-15.json) uses the A1.1 week (9–15 November 2026 inclusive) and its federal workplace rule. Its SHA-256 is `da9e10b36156a93ffc16d98b84d4ed392121f098b6a8972c33694b03cdbe45ea`. The file is outside the discovery fixture and runtime directories. Use it only on the scoring side of the blind pilot. The frozen root manifest remains byte-identical to commit `e97dd8e`.

**Evidence and limits.** Three complete visible contest-document lists plus the dated top block of a fourth listing supplied 35 index rows; the scoring set has ten in-week publications. Three contest identities qualify for the active view, and two publications concern previously homologated DF roles in one historical contest. One of the ten is scored for its publicly listed existence only; the restricted consultation behind it was never used as evidence of its contents. Each label identifies its publication origin and the official passage supporting workplace or lifecycle. The listings were selected through targeted answer-key research. Use them to score known cases; they cannot estimate federal recall. No complete DOU section or extra-edition series was enumerated. All seven dates retain that limitation, including the weekend.

**Independent review.** Sol 6.1 Low authored the key. Sol 6.1 High checked all four dossiers, the role-specific locations, in-window publication dates, historical status, preserved PDF digests and the unmodified seed manifest. The developer corrected the scope of a judicial update and downgraded an inferred schedule amendment to unknown. The final review accepted the bounded child; provisional career labels remain unscored pending A1.3.

**Replay.** From the repository root, validate syntax with `python3 -m json.tool docs/verification/dentro-rebuild/answer-key/a1-federal-20261109-15.json` and use `shasum -a 256` on that file and the A1.1 manifest to identify the reviewed inputs. The local date, reference and integrity checks returned: `PASS: 35 indexed listing rows; 10 unique in-window publication references; frozen discovery manifest unchanged.` This was a read-only public-source research run within the 45-minute limit. No application, database, GPU or deployment was exercised. Next ready assignment: A1.2b, the MG state answer key for the same week.

## A1.2b receipt · 2026-11-16 · MG state answer key verified in isolation

The [evaluation-only MG state answer key](../../verification/dentro-rebuild/answer-key/a1-mg-state-20261109-15.json) covers official publications from 9 through 15 November 2026, São Paulo time. Sol Low labelled the sample. Sol High independently verified SHA-256 `1f6346e1cd2aa9a52887b4222a2dec9438d761e831a8f52c2e27bc371aad60fd`. The federal key and frozen crawler inputs retain their previously recorded hashes.

**What to score.** Expect 13 distinct publications. Five link to three concursos with verified employer, roles and workplaces: three preliminary EMATER lists, one Unimontes amendment and one SEJUSP amendment. For eight more Unimontes amendments, score discovery and publication identity only. Edital 16 appears on both the university list and in the Diário and counts once. Three exclusion examples cover an MGS simplified selection under CLT, an internal MPMG career move and a FAOP artistic competition. Other finds outside the sample require their own evidence before counting them as errors.

**What was checked.** The three bounded document lists contained 23 rows. The state gazette calendar showed five regular editions and a Saturday extra. The dated search for *concurso* returned 20 matching pages. Sol High repeated the publisher query, compared every page reference, and checked the underlying gazette pages and role documents. The November 10 EMATER notice corroborates the three preliminary lists. The November 13 SEJUSP amendment changes cutoffs for admission to the training course. For Unimontes the reviewer checked the nine institutional amendments against the November 12 and 13 gazettes. Only Edital 16 has a fully checked role dossier in this sample. Other state publishers and terms outside that query have incomplete coverage.

**Verification.** Recompute the frozen revision with `shasum -a 256 docs/verification/dentro-rebuild/answer-key/a1-mg-state-20261109-15.json` and check syntax with `python3 -m json.tool` on that file. The independent structural and source checks were followed by this local integrity result: `PASS: 13 distinct expected publications (5 dossier-backed, 8 presence-only); 3 exclusions; 23 listing rows; 20 gazette page hits across 6 editions; frozen roots and federal key unchanged.` Accepted within the 45-minute cap using read-only access to public sources. The next geographic key is A1.2c, Belo Horizonte municipal.

## A1.2c receipt · 2026-11-16 · Belo Horizonte municipal answer key verified in isolation

Sol Low labelled the [municipal answer key](../../verification/dentro-rebuild/answer-key/a1-bh-municipal-20261109-15.json) for 9–15 November 2026. Sol High reviewed the final bytes with SHA-256 `42a4603c9e47e93a5b922f76f39e957e7411599063e1e890b87eacad69c018a5`. The three geographic keys are available for blind scoring. This card measures the evidence for expected results. Crawler performance requires a separate run.

**What to score.** Fifteen distinct acts concern seven concursos. Thirteen update five concursos whose final results were already homologated. Revoking an individual appointment or extending the concurso’s validity leaves it historical for the candidate-facing active view. Two further acts concern preparations: the municipal executive authorized procurement of Cebraspe and the Fundação Municipal de Cultura corrected its existing IBGP contract. Both acts count for discovery. Eligibility for the active catalog remains unscored for those two concursos. Seven dated exclusions include hospital temporary selections and cultural awards.

**Discovery controls.** The official calendar returned seven editions, including second editions on November 11 and 14. The seven summaries contained 491 distinct entries. A keyword and context check of the native text on all 238 PDF pages found recruitment evidence under generic administrative headings. This included the cultural foundation’s contract extract. The institutional opportunity index contained 206 rows. The 17 contest and selection tables checked there showed seven in-week rows. One SMPU revocation row linked to a SUGESP appointment; its PDF and the actual published act establish the correct identity. Câmara’s 27 entries in these editions yielded no qualifying recruitment act. Coverage outside the checked channels and information embedded only in images or annexes remain unverified.

**Independent verification.** The reviewer checked published HTML and official hashes for all 15 acts, the seven date queries, edition summaries, Câmara entries, exclusions and identity evidence. The review corrected a role-evidence citation and the source-table counts. The final local replay returned `PASS: 7 editions, 491 distinct entries, 238 PDF pages, 15 expected acts across 7 concursos, 7 exclusions. Frozen discovery inputs and earlier keys match.` Validate the saved revision with `python3 -m json.tool` and `shasum -a 256` on the linked key. Accepted within 45 minutes using public-source reads. A1.3 still owns the cross-geography rules and replay cases, including partial homologation and a backdated extra edition.

## A1.3 receipt · 2026-11-16 · scoring rules verified in isolation

The [scoring guide](../../verification/dentro-rebuild/answer-key/A1.3.md) defines how an evaluator takes a saved blind run, matches public evidence and reports outcomes. The [scoring key](../../verification/dentro-rebuild/answer-key/a1-scoring-20261109-15.json) freezes 38 expected publication presences (10 federal, 13 MG, 15 BH), 14 contest identity scopes and 22 sampled roles. Its 82 controls consist of 53 sourced cases and 29 simulated cases, scored over 212 fields. Acquiring an excluded document is allowed. Admitting it as a qualifying concurso fails. Absence is decidable only in a checked scope. An unlisted act goes to adjudication. Historic acts can earn discovery credit while their closed roles stay out of the active feed.

The CPNU evidence closes two sampled roles and preserves the limits of that act. A simulated two-role concurso tests closure of one role while the other remains active. A separate three-poll simulation finds a late-listed extra edition, inserts it by official publication date, and expects zero new extractions on the unchanged third poll. All synthetic cases stay outside the official publication count.

Sol Low authored the evaluation packet. Sol High independently resolved 91 evidence pointers and tested 70 public source identifiers. Removing each of the 38 publications, or each of the 212 required decisions, failed the corresponding check. Review corrected false credit for entire listings or gazettes and added disambiguation for official alternate sources. The 13 regression tests passed. The CLI returned exit 0 for the reference answers and exit 1 for an empty run. An independent mixed submission produced: `PASS: two official origins count as one act; a bare listing adds none; closing both roles after one role is homologated fails the CLI check.`

Reviewed SHA-256 revisions:

| Artifact | SHA-256 |
|---|---|
| Scoring guide | `9b9e879c4c0515204fa0a8741a8b0390d97ed86f7ab29e7045bdf8ea534fefb8` |
| Scoring key | `28c51ccb3e1dfa801deb7af679d4bf4a3a5225c46ff8b5028dbe2417a1fb79cb` |
| [Evaluator](../../verification/dentro-rebuild/answer-key/a1_score.py) | `925a956b5ff75d75b3a846294c07152e4011a62bc1896be795c79af8d75573ab` |
| [Regression tests](../../verification/dentro-rebuild/answer-key/test_a1_score.py) | `d1ae08a10d2e37f7277cea239999df16f5b80e23c601fe6697fabb4b6e14a241` |

All five inherited inputs match their frozen hashes. A1 closes within the card’s 45-minute cap. The official source bodies were not archived as a full corpus. Unverified career labels and coverage outside the sampled sources remain unscored. Production behavior and measured crawler recall require the later blind run. No live service was exercised.

## A2.1 receipt · 2026-11-16 · data ownership design accepted

The [ownership map](data-ownership.md) assigns each durable decision to one host and names the copies allowed on the other. Sol Low mapped the target design and the legacy records that need preservation. Sol High independently checked the account, profile, saved-item, upload, chat, public archive, queue, Compose and backup paths, then traced two users uploading identical content, public evidence shared across concursos, account deletion, restore and loss of the connection between the hosts.

In the inspected implementation a private document has both a database record and a separate file. Recovering the record alone does not recover the upload. The map specifies how a future inventory will reconcile both, retain aliases and citation dependencies, and flag missing files or unresolved ownership. Existing saved links and recovered session records each retain their own meaning when assessing current rights.

Final reviewed SHA-256 is `84b320d524a74acdc1ac1dfc3f036104ca74c0a1fabfa3ef66b615ec7a057a9e`. Independent verification returned `PASS: final reviewed SHA-256 matches; 16 local links resolve; no trailing whitespace.` This was a repository and design review within 45 minutes. Live row counts, object availability, access isolation and backup recovery require separate checks. A2.2 owns versioned transfers and replay. A2.3 owns the selection, closure and retention examples.

## A2.2 receipt · 2026-11-16 · durable transfer contract verified in isolation

The [v1.0.0 transfer guide](transfer-contracts.md) freezes exact durable message and acknowledgment fields, directions, size/type limits, digest encoding, identity, sequence and revision rules. Its payload register covers refresh, private ingest, revocation, erasure, retention grants/fences, public catalog revisions and processing receipts. Unknown versions and conflicting ID reuse fail before any receipt or processing effect. Duplicate committed delivery returns the stored receipt. A normal delivery acknowledgment leaves physical erasure pending.

Sol Low wrote the guide, [reference model](../../verification/dentro-rebuild/contracts/transfer_contract.py), [synthetic payloads](../../verification/dentro-rebuild/contracts/fixtures.json) and [regression tests](../../verification/dentro-rebuild/contracts/test_transfer_contract.py). Sol High independently reviewed the final bytes and exercised replay, rollback, gaps, withdrawals, lost acknowledgments, account deletion, late private work and restore. Corrections added current-authority checks, acceptance of matching cleanup receipts for deleted owners, immutable object-generation checks on both host models, malformed Unicode/type rejection and upload denial during unreconciled restore.

Final independent output was `Ran 23 tests in 0.266s`, followed by `OK`. Additional probes returned `PASS: 1029 boundary substitutions; no unexpected exceptions.` and `PASS: 15 rejection/rollback checks; same-ID cross-owner isolation; partial erasure, owner reuse, invalid marker and restored upload denial.` Parent reran all 23 tests successfully. All six guide links resolved. The review used Python 3.14.3 and stdlib-only synthetic, in-memory states with no application imports.

| Artifact | Reviewed SHA-256 |
|---|---|
| Guide | `9122286633190f0caec978682cb670768625433a2382be8113a8022815366a78` |
| Reference model | `d11fbbc04030000d1aaaceae999fcc32b9f70bb3862097dbd1c172dda0209f06` |
| Tests | `09930f769725dd47eb3b3570ee7c2e46451db556950768c7b7c2c68f1749cf1d` |
| Fixtures | `59571873891656d6e1949170fb68c556330366d5ab3751a83bcaa69ce563ba98` |

A2.2 accepts the durable control-plane base and reference replay/deletion behavior within the 45-minute cap. The guide reserves full E1/E3 domain fields, registry replication and exact transient upload/retrieval/inference wire schemas for review before their consumers integrate. Actual HTTPS credentials, PostgreSQL atomicity, storage cleanup, authoritative checkpoint acquisition and staged public restore remain B/F/G/H gates. A2.3 still owns selection and closure races. No deployment or running service was exercised.

## A2.3 receipt · 2026-11-16 · selection and retention examples verified in isolation

Sol Low defined [selection, closure and retention](selection-retention.md), with a [synthetic decision model](../../verification/dentro-rebuild/selection/decision_model.py) and [regression tests](../../verification/dentro-rebuild/selection/test_decision_model.py). Sol High independently checked the approved contracts, final bytes and decision examples. A known preparatory stage permits selection; unknown consequential dates hold new admission. Registration closure blocks new analysis for its offering while preserving existing work and consultation. Final homologation retires only the proved role/specialty/workplace/cohort. Late changes re-evaluate original selection times while preserving notes, independent citations and ambiguous protections.

The examples freeze conservative mechanics for open details in the approved design: one contest occupies one of three active slots across its offerings, archiving releases the slot while retaining dependencies, exact normalized cutoffs are exclusive, and a deletion claim that wins the reference race requires subsequent recovery into a separate generation. The guide records why. Production retention durations remain a policy decision before automated expiration.

Review corrected incomplete cutoff comparisons, loss of independent references for one owner, unsupported deleted-owner references, incomplete membership proofs and a higher-source-revision/lower-selection-watermark race. That last case now invalidates old retirement proof while retaining the maximum selection watermark. A bare fence or delivery receipt cannot substitute for an immutable complete manifest and actually applied references.

Final test output was `Ran 26 tests in 0.002s`, followed by `OK`. Sol High independently passed 271 probes, including all 24 orderings of four slot contenders and dependency release, delayed fence and generation cases. Parent repeated the suite and the targeted reopening case: `PASS: newer reopening invalidates old cleanup proof despite an older selection snapshot.` Six guide links resolved. Inherited architecture, plan, ownership and transfer documents retain their original bytes.

| Artifact | Reviewed SHA-256 |
|---|---|
| Guide | `bbd4bc45b044feb9bf988052fc112f85bc146316d2db5d685c01348e21250cf8` |
| Reference model | `5cc794f196a350a958fc9a5635a89344a9a5122fdc910ee8cc0cb2aacc75c884` |
| Regression tests | `61181150e4d03a3416cbb87af11b2a4b01ab075849586c144492146c8e590b32` |

A2.3 closes within its 45-minute cap. A2's refresh, withdrawal, erasure and pre-closure selection walkthroughs, authority assignments and inventory method are now reviewed baseline contracts, closing Phase A at design level. Real inventory, current-authority checks, complete domain schema and grant-manifest reconciliation, SQL serialization/crash recovery, host-to-host races, actual file recovery and browser behavior remain B/E/F/H acceptance work. The models receive trusted complete scope inventories/manifests and illustrate serialized transitions; they cannot establish those inputs or distributed guarantees. No service or live data was changed.
