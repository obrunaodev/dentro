# Phase C · Dynamic notice handoff regression

Implemented and tested locally on 2026-11-17 UTC: a standalone acquisition command connects retained Diário notice evidence to an official institution/event list and its public attachments. It appends unlabelled discovery candidates to a new week output. It has no browser interface, catalog admission, continuous scheduler or deployment. The sealed blind acquisition and its score remain unchanged.

## Observed result

Offline replay finds **three additional dated attachment candidates** from the previously missed EMATER notice: the preliminary registration, special-condition and reserved-vacancy lists, each listed by the official institution on **2026-11-10**. It acquires the special-condition PDF, **87,512 bytes**, SHA-256 `3fcd7803952788bec8607c7408419e31f45abe7d1e2e1ad59953b55a37b905f6`. Registration and reserved-vacancy file transfers exceeded the existing **3 MiB** response cap on one live attempt each; both remain discovered with `download_status=bounded` and no attachment-body hash. Overall outcome: **bounded**.

The notice is retained MG page 39 in `pages/mg-2026-11-10.pdf.json`, exact text offsets **11278–11614**, with page-file digest `d6fe411407bd296c3a73b7cd72993929271987972b71fe3ef83875ab8c19fc13` and original API-body digest `70b9119cfae3c42c704e47e47d39bbe2ac57ef2bc0e0c76734b7e3e39fb44435`. The command obtains the unambiguous printed `www.emater.mg.gov.br` from that span. The separately captured [official root](https://www.emater.mg.gov.br/) links a **Concurso Público 001/2026** page; the reader selects it by the notice's normalized edital number/year rather than a stored event ID. The [derived official event page](https://www.emater.mg.gov.br/portal.do?flagweb=novosite_concurso_publico&grupo=1193) supplies each individual title, date and download link in its own `files-horizontal` HTML row. Date inheritance is limited to that document's intermediary chain, never a page header.

The original notice also prints the organizer domain across interleaved PDF columns. That broken address is not reconstructed by guessing. This regression follows the institution's independently sufficient public list; it does not demonstrate an organizer reader. Cross-host órgão→banca→file traversal is covered by synthetic boundary tests only. A historical institution route absent from the finite offline capture, a JavaScript navigation link, and unexecuted page scripts remain explicit gaps. The two over-cap transfers are retained as failures rather than substituted with known answer files. **Phase C remains open; the frozen nine-miss measurement is unchanged.**

## Reproduce without network or database writes

From the repository root, use a fresh output directory:

```sh
python3 -m rebuild.blind.handoff_week --acquisition docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition --policy rebuild/blind/handoff_sources.json --replay-capture rebuild/blind/fixtures/emater-handoff --output /private/tmp/dentro-handoff-replay-new --start 2026-11-09 --end 2026-11-15
```

Observed output:

```text
{"notices": 1, "additional_candidates": 3, "deferred_notices": 0, "status": "bounded", "statuses": ["bounded"]}
```

The new output contains `handoff.json`, digest-keyed bodies, and `candidates.jsonl` with the original **1,946** rows preserved byte-for-byte plus **3** new rows. Each new row preserves the notice's `lane` and `source_id`. Listing-only rows have `inspection_level=metadata`, `evidence_sha256` equal to the real official listing digest, and `attachment_sha256=null`; the one acquired PDF has `inspection_level=body` and its actual file hash. `notice_locator`, `origins`, listing rows, parent edges and response receipts retain the provenance. Separate intermediary attachments keep separate hashes without inventing an aggregate document hash.

The [official regression capture](../../../rebuild/blind/fixtures/emater-handoff/manifest.json) contains three retained response bodies and two recorded cap failures. The [machine-readable regression receipt](evidence/c-handoff-discovery/receipt.json) records the replay; neither is part of the sealed blind input. These are post-blind regression results, not a new blind measurement or proof that all nine earlier misses are fixed.

## Scope and checks

The generic implementation uses source-level HTTPS origin/path scopes and explicit cross-source authority edges. Its supplied pilot configuration covers only the MG Diário, EMATER and Gestão sources. It does not configure named concursos, document IDs, expected labels or expected-answer URLs. Same-host paths outside approved scopes, unapproved cross-host transitions, changed receipts and private-address connections cannot silently establish evidence. The pilot required direct receipts. The current durable navigation rule is described below.

Static HTML readers support explicit date rows in lists, tables, paragraphs, articles and recognized document divs, generic captions, intermediary pages, next/numbered pagination, URL deduplication, content deduplication and separate source origins. Fixed run budgets cap 12 notices, 24 request allowances, 90 network seconds and 16 MiB of conservatively reserved bytes; each response is at most 3 MiB. Depth is 5 and each notice examines at most 1,000 links. Deferred work and partial failures remain in the receipt. The input adapter supports retained page text and retained body excerpts with an explicit nearest edital/concurso context; other forms are reported as unsupported rather than negative coverage.

Unsupported protocols include public JSON APIs, form submissions, arbitrary JavaScript, browser rendering and general PDF column reconstruction. Scripts/forms/embedded controls leave a dynamic-coverage gap even when static links succeed. Application extraction, publication eligibility and catalog admission are later stages. No running service, database, GPU configuration or sealed benchmark evidence was changed.

```sh
python3 -m unittest rebuild.blind.test_handoff rebuild.blind.test_handoff_week
python3 -m unittest discover -s rebuild/blind -p 'test_acquire_week.py'
```

The first command exercises cross-host and path trust, event identity, source/date provenance, generic captions, row-date isolation, pagination/loops/limits, oversized and unavailable attachments, duplicate URLs/content, multi-file intermediaries, later recovery, compatible output, deterministic replay and rejected input tampering. The existing acquisition tests remain separate.

Observed test output:

```text
Ran 24 tests in 2.472s

OK
Ran 6 tests in 0.001s

OK
```

Strongest alternative considered: pin the known event and attachment URLs in a special EMATER recipe. Rejected because a successful answer-key replay would not demonstrate notice-driven event discovery. A general browser crawler would cover more dynamic sites, but it has no qualified runtime here; unsupported dynamic behavior stays visible instead of implying production coverage.

## July 29 opening attachment and page 2 workplace

The official date-range reader retained three editions on July 29 and three on July 30, 2026. The July 29 Diário do Executivo, edition 330571, contains the EMATER-MG opening extract on page 26. Poppler's raw reading order recovered the bounded notice at offsets 2386–3377 of that page. The notice identifies Edital 01/2026 and prints both the EMATER and Gestão de Concursos addresses. The official range response, decoded Diário PDF and exact page text each have a retained digest. The publisher served an unrelated intermediate certificate. The local retry validated the correct intermediate from the leaf's certificate-issuer reference against the existing OpenSSL trust store and checked the original hostname before using it for that publisher. [July 29 official reader](https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao=2026-07-29)

The normal durable `handoff-v1` runner replayed the retained public HTTPS responses in the D4 isolated candidate. Its only URL inputs were the two addresses printed in the notice. It derived the agency contest link and retained seven dated PDFs, including the original Edital listed by EMATER on July 29. The opening PDF is 836,881 bytes with SHA-256 `a9652ad6908191c1f3766b20386bcfb732de1b646fb22d68312feb00ef3c9316`. D1 committed one object and one source origin after a signed GET matched the captured bytes. D2 checkpointed page 2. Replaying the same route made zero C requests, added zero D1 bodies or origins, and left D2 idle. [EMATER contest page](https://www.emater.mg.gov.br/portal.do?flagweb=novosite_concurso_publico&grupo=1193) · [Agency opening PDF](https://www.emater.mg.gov.br/download.do?id=93386)

On that exact page, the native word boxes place **Analista de Sistemas I** and **Belo Horizonte** on the same printed row under the **Emprego Público** and **Local da Vaga** columns of Quadro II. The role and city share the vertical interval `[664.984764, 674.744764]` points. The city and vacancy header share the horizontal interval `[417.45, 461.09]` points. The check rejected the same document identity claim with the Fundep digest, the neighboring city Almenara and the header Remuneração. The first cold Docling attempt reached the standard tool deadline. An unchanged retry qualified the exact page, and a further run reused the cached layout and decision. Recomputing the stored proof matched cells 78 and 85 in physical row 16, and the city and its header both occupy column 6. The artifact records field evidence only. The offering and lifecycle pipelines remain outside this verification. [Native and layout evidence receipt](evidence/c-emater-official-opening-20260729.json)

The agency PDF assigns execution to Fundep in section 1.1 and names the organizer's website in section 1.10. The captured Gestão homepage then leads through its named contest card to the Fundep event, whose July 29 row serves a separate 992,772-byte opening PDF with SHA-256 `c9780f72c31b4ee1d4cd2ecfca65fb0bc24326eacdd3801b69946cb5d70ae193`. This digest matches the prior D3 fixture. The organizer chain was verified separately from the normal C-to-D run. [Gestão de Concursos](https://www.gestaodeconcursos.com.br/) · [Fundep contest](https://fundep.selecao.net.br/informacoes/71/) · [Fundep opening PDF](https://anexos-r2.selecao.net.br/uploads/590/concursos/71/anexos/7f2b78b6-e84c-406f-bbee-2d4962e9c979.pdf)

The dated range selector `range_handoff._notice_spans` found no authorized span in either the layout text or the raw-order page. The layout interleaves columns, and the raw-order text still separates the nearest repeated edital reference from the contest phrase required by the selector. The manually delimited source span was passed to the normal retained-notice input. Its organizer branch recorded an explicit deferred gap because `handoff._visit` required a direct receipt at `_validated_size`, while Gestão returned two redirects. A separate parse of the captured destination reproduced two conflicting login input attributes at `ListingHTML.handle_starttag`. The organizer's contest card puts the title beside a generic `Saiba Mais` anchor, leaving `ListingHTML.rows` without event identity in that link. Fundep's HTML declares ISO-8859-1 and fails the UTF-8 decode in `handoff._expand_html`. These boundaries remain open for normal organizer discovery. The capture and exact case inputs are at `/tmp/dentro-emater-official.3Se83e`. Handoff and native regressions returned `Ran 46 tests in 3.877s` and `OK`.

The direct-PDF bridge requires a reviewed exact-issue qualification for the PDF's publisher. The Fundep event proved the organizer copy's source independently. The isolated candidate's three database and storage containers were returned to their original stopped states, with their volumes and case receipts preserved.

## Durable navigation redirects

`handoff-v1` accepts up to three redirect responses for a notice root or navigation task before event selection. Every destination must be HTTPS inside the same most-specific reviewed host/path scope, and the literal query must stay the same. The live transport checks each destination before issuing its request and the reader rechecks the retained receipt. A successful redirected navigation task requires HTML. The listing checkpoint retains the requested URL, every hop and the final URL and body digest. Relative links resolve against the final URL. Successful hops count against the existing 24-request slice bound. The runner reserves the full hop allowance before navigation and charges that allowance if a failure prevents a complete receipt.

Selected events, pagination and attachments still require direct receipts. A cached redirected navigation body cannot supply a direct event receipt, even when the requested URL is identical. A cross-source link continues to rely on its explicit reviewed edge. The strongest alternative was to accept every transport-permitted redirect as a source alias. That would pass authority from a navigation receipt to a selected event or a dated PDF without a corresponding source link.

The live isolated run `c179d94cc5201031ab61409055be3707210d7404bcf0427ca0ab1ae5b2266283` and retained replay `b85b9610ee70dec7d0a0a1e3e5bf58c6ef24aaee712bb56300479684a2384818` both committed checkpoint 0 for the printed organizer root. The sequence was `/` (302), `/site/` (302), and `/site/site/default.aspx` (200). All three URLs resolved to the existing organizer scope. PostgreSQL rehashes gave `fe3b95901013eee9b59d9092d44b855498821e02c735645dc288b673ee2023ab` for the live HTML and `438973249482ee0885de078ca589e803138abe470690bcba44d1ce3bab99b297` for the retained HTML. Both commands accounted for three requests and stored the same parser gap, `Conflicting duplicate HTML attributes`, with zero derived event edges. The audit export `/private/tmp/dentro-emater-amendments.ifNxZc/redirect-receipts.jsonl` has SHA-256 `41e11b32ac76f590a9966dd5c725b1e2acc5582511c23f1ad2aae3de6aa3dfd4`.

The blind suite printed `Ran 60 tests in 10.844s` and `OK`. The durable handoff, route and listing suites printed `Ran 36 tests in 10.702s` and `OK` on PostgreSQL 16. The streamed attachment regression suite printed `Ran 4 tests in 6.403s` and `OK` with the isolated object store. The controls include the late unapproved hop, separately reviewed paths on the same host, a changed query, HTTP downgrade, private IP literal, ambiguous paths, a PDF at the end of a navigation redirect, role-specific cache selection, and resumption at the request bound.

## Static handoff and form input names

The captured organizer HTML contains two conflicting `name` attributes on login inputs. The handoff's static listing parser omits `<input name>` from its parsed attributes. Its body receipt still hashes the exact source bytes. The reader retains its checks for all other conflicting attributes, including link targets, IDs, structural classes, publication selectors and form actions. The shared HTML parser keeps input names for archive readers that select form fields. The strongest alternative was treating duplicate attributes as benign throughout the shared parser. That would allow competing values into reviewed archive selectors and link identities.

The fresh active run `0af7aa45501750be05c4a5321047876e60b285ea795d3919e99e96a500a86086` and the retained run `d10f3c19522cf4a2842580988ef128ac8bba54a1bd6f3a2db91cc9166e4e8e8f` each committed the three-hop organizer receipt and reached `No supported dated/event edges; JavaScript not executed`. PostgreSQL returned the same retained bytes as the earlier duplicate-attribute failure. The parsed Fundep anchor has `Saiba Mais` as both caption and row, with the contest title in a sibling element of the same visual card. The durable planner produced zero event edges from those anchors. The current scan retains the employer branch for later tasks. The verification export `/private/tmp/dentro-emater-amendments.ifNxZc/static-input-receipts.jsonl` has SHA-256 `7486f1ea9dd4589e6774bcce95207198f036c50059e84ed6c866e6a4600a8981`. [Official organizer root](https://www.gestaodeconcursos.com.br/)

The blind suite printed `Ran 62 tests in 13.949s` and `OK`. The durable handoff, route, archive selector and issuer policy suites printed `Ran 54 tests in 9.725s` and `OK`. The new controls check that the parser follows only the ordinary dated PDF link when both a login form and a static attachment appear, and that an authority or selector conflict still blocks link expansion.

## Literal navigation paths

The navigation guard checks the first URL, each raw redirect location and the stored chain for ambiguous path syntax. Percent escapes, repeated slashes and semicolon path parameters can cause a request to reach a more specific origin path than the literal scope comparison finds. Each fails before the next request. Percent escapes in queries are preserved and compared literally. In the regression fixture, the decoded restricted path and its escaped letter, escaped separator, repeated slash and semicolon variants would select different scopes under literal matching alone. Both live and retained navigation reject those variants. Decoding before matching was the strongest alternative. The differing URL interpretation at the source would still govern the actual request.

The live active route `2be75c3f2ab5dfb71f93c3d0280d435c5985ed75c4ffab00038fe79889bfb50f` and retained route `cb7114f43df8b090411c2c6ca3fccaf4371352ee89fcd793520c39863af244f8` accepted the three exact organizer paths and checkpointed the original request and final HTML. Both used three requests and reached the same unsupported card-link gap. The blind suite printed `Ran 63 tests in 10.109s` and `OK`. The PostgreSQL handoff, route and listing suite printed `Ran 36 tests in 12.531s` and `OK`.

## Static organizer event cards

Before selecting an event on a reviewed organizer page, durable handoff can associate one generic call to action with a separate heading in the same bounded `article`, list item or three-branch publication card. A three-branch card has one distinct publication marker, one heading branch and one link branch. The publication marker establishes the card's shape. The destination still receives its own date evidence. The parser requires exactly one heading and one anchor in the selected card, rejects nested competing card boundaries, and matches both the notice's issuer and its single edital identity in the heading. It preserves the original caption and row, and stores the exact heading separately in the C edge. The strongest alternative was matching the full enclosing card text. That would lend authority to a title or issuer name in a neighboring source block.

Under the original policy, scan `efe84539734006db137e10098cb41b8f7629affd0e892ec8b68f20ba574a8780` recorded `Destination outside approved source scopes` for the derived Fundep event before requesting it. The separate live scan `bf1ce9389024c792cc8a04cd53048f54be50ac293f58d30c4dd9c2280844ae96` and retained scan `4b8c01b710682822ec5a0c60e914fb573783b3c90633fbd2dd231e725791aa69` used the previously reviewed organizer and attachment scopes. Each persisted the single `Saiba Mais` event edge and the exact sibling heading `CONCURSO PÚBLICO DA EMATER-MG - EDITAL Nº 01/2026`. Checkpoint 2 retained a direct HTTP 200 event receipt. The raw live and retained event bodies both declared ISO-8859-1 in the HTML and the current UTF-8 parser stopped at byte `0xc1` at position 4088 before deriving an attachment. A separate live guarded GET reported `Content-Type: text/html; charset=ISO-8859-1`. [Official organizer](https://www.gestaodeconcursos.com.br/) · [Official event](https://fundep.selecao.net.br/informacoes/71/)

The audit `/private/tmp/dentro-emater-amendments.ifNxZc/card-receipts.jsonl` has SHA-256 `b2248adf5ac0be13dbec721e55105bbac45770d2d318420e3fbd236e2dbc9e93`. The blind suite printed `Ran 65 tests in 11.884s` and `OK`. The durable handoff, routes and listing suite printed `Ran 36 tests in 10.395s` and `OK`. The new tests cover neighboring cards, combined text, hidden headings, competing headings, duplicate links and multiple independent same-identity cards.

## Explicit organizer event charset

The reader keeps the exact HTTP Content-Type alongside the original body digest for direct HTML receipts. Only an already selected, direct organizer event in the durable handoff can use an explicitly declared ISO-8859-1 charset. Existing receipts without this field keep the UTF-8 path. The parser rejects conflicting HTML declarations and unsupported or ambiguous HTTP values. It retains the original bytes.

The PostgreSQL suite printed `Ran 42 tests in 11.583s` and `OK`. The independent retained normal CLI run `86576a1b1388074d7054546b6f628ae2b987b05e405cb1abad80a25fcdf526e8` reached the exact Fundep event and persisted seven dated July 29 attachment edges, including the original edital. Its HTML body SHA-256 was `b633ee8cd20d407ab39e01d5660772632ba95627e19123a79bcbc055697ba352`, with the HTTP charset still present on the receipt. The first PDF task in that slice was absent from the retained capture and recorded that reason. The slice ended with zero completed acquisitions and 13 pending tasks. This receipt verifies event decoding and attachment discovery. The PDF storage and later amendment authority checks retain their separate gates.

The strongest alternative was falling back to Latin-1 whenever UTF-8 fails. That would produce readable characters for arbitrary bytes and could conceal contradictory transport metadata. The actual HTTP declaration makes this scope independently verifiable.
