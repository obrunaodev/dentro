# DOU daily listing from INLABS

Status: implemented and tested locally (2026-12-02); not deployed. Approved by Bruno on 2026-12-01.

## Why

Dentro finds DOU publications through the root `federal-publication-discovery` (`rebuild/listings/range_dou.py`). It walks from the gov.br service page to the DOU reader and parses each section's `leiturajornal` page. Every row it stores is a DOU listing row, identified by the portal ID in its article address (`www.in.gov.br/web/dou/-/<slug>-<publication_id>`).

That walk has found nothing since 2026-11-26:

| Days observed | What `in.gov.br/servicos/diario-oficial-da-uniao` answered |
|---|---|
| 2026-11-26 to 11-27 | HTTP 502 |
| 2026-11-28 to 11-29 | HTTP 404 |
| from 2026-11-30 | the 247-byte "Request Rejected" firewall page, sent with HTTP 200 |

On 2026-12-01 one plain request from iaia to `leiturajornal?data=30-11-2026&secao=do3` also got "Request Rejected" (support ID 572286198714603481). So the whole DOU site now refuses iaia, the listing included. The page viewer at `pesquisa.in.gov.br` still answers.

We will not try to get past the firewall. INLABS is the Imprensa Nacional's channel for automated access, and the reader on iaia (`dentro-inlabs-reader`, since 2026-12-01) already stores every act of every day.

## What INLABS gives, and what it does not

Each act in an INLABS file carries:
- the section and edition number;
- the printed page and a link to that page in the page viewer;
- the act type (`artType`), the issuer chain (`artCategory`) and the heading;
- the full text;
- `idMateria`, an 8-digit ID that is the same in every file of a split act.

It does **not** carry the portal ID or the article address. All 1,955 Section 3 XML files of 2026-11-25 were searched for `in.gov.br/web/dou`, and none contains it. So a row built from INLABS cannot pretend to be a portal row.

## Design

A second DOU listing source, kept apart from the first. Nothing that reads `adapter = 'dou'` rows changes.

### L1. The INLABS listing (new)

When the reader marks a day `complete`, it writes one checkpoint for that day into `dentro_iaia_date_range_checkpoint`:
- root `federal-inlabs-listing`;
- adapter `dou_inlabs`.

The checkpoint's fields:
- **`publications`:** one row per Section 3 (`DO3`) act. Each row holds:
  - `publication_id` = `idMateria`;
  - `section`, `title` (the heading), `publication_type` (`artType`) and `issuer` (`artCategory`);
  - `excerpt`, the first words of the text;
  - `date`;
  - `locator`, with `edition_number`, `page` and `pages`;
  - `url`, the page-viewer address of its first printed page, which is the address the catalog contract already uses for DOU pages;
  - `listing_url`, the INLABS download address of the section file.
- **`requests`:** one receipt per section file (URL, size and SHA-256). The file itself is already kept in the reader's content-addressed `bodies` folder.
- **Replay:** re-reading the retained section file has to give back the identical row. This is the same guarantee `range_dou_pages._plan` gives for the portal listing.

Why Section 3 only: a day's rows from every section, with their text openings, would exceed the checkpoint's 10 MB limit. Concursos are published in Section 3. Its extra editions (`DO3E`) are left out because the printed-page proof only handles the regular Section 3 (`range_dou_pages._locator`).

Why a separate adapter instead of filling `adapter = 'dou'`:
- the portal consumers re-parse the saved `leiturajornal` HTML and require an in.gov.br article address, and INLABS rows have neither;
- `inlabs_link.listing_rows` reads every `dou` row, so INLABS rows there would link to themselves.

### L2. Full-edital worker reads INLABS rows (changed)

Candidates stay source `dou`, so the proof, review and catalog code that handles DOU editais applies unchanged. They take the ID `inlabs-<idMateria>`, so they can never collide with a portal candidate. In `daily_edition` and `daily_edition_store`:
- **Candidates:** Section 3 acts (`DO3`, `DO3E`) whose type or heading marks an edital, the same filter as the portal path uses today.
- **Finding the work:** the scheduled daily check only knows the portal listing, so the worker also reads, when started with `--inlabs-bodies`, the oldest INLABS listing day it has not read. It records each day it reads in a new table, `dentro_iaia_inlabs_listing_read` (migration 0184), together with its candidates, in one transaction.
- **Identity:** `candidate_id = digest(['dou', 'inlabs-<idMateria>'])`.
- **No double counting:** a day the portal listing already gave rows for (through 2026-11-25) is marked read with no candidates. Matching INLABS acts to portal rows one by one is not safe here: on 2026-11-19 two editais share the title "EDITAL DE 18 DE NOVEMBRO DE 2026", so their link stays ambiguous and a per-act rule would let them in twice.
- **Verifying the listing:** re-read the retained section file, as in L1.
- **Capture:** `capture_inlabs` as built in I3, with a listing check for INLABS rows:
  - the row's `idMateria`, edition, first page and date must match the act;
  - there is no article address to check.

  The manifest stays version 2. Its `listing` part holds the INLABS identity, and its `url` is the page-viewer address.

### L3. Catalog contract (changed)

`edition_opening_policy` and `legacy_edition_store.known_reference` use `title`, `date`, `locator.page` and the issuer, all of which INLABS rows have.

The delivery contract (`rebuild/catalog/official_wire.py`) accepted a DOU daily source only with an `in.gov.br` article address that ends in its portal ID. It now also accepts the ID `inlabs-<digits>` with the page-viewer address for the source's publication date, journal 530 (Section 3) and a positive page. Every payload that was valid before stays valid. But the VPS side checks deliveries with this same module, so it must run the new code before an INLABS edital is delivered, or the delivery is refused.

## Not covered (still blocked)

- **The daily notice pipeline** (`daily_qualification`, `daily_dou_store`). It re-parses the portal listing too, and stays without new days.
- **Authorizations** (`range_dou_authorizations`, DO1). It needs article pages and the portal listing, and stays blocked. It is part of the follow-up work to switch authorizations and legacy recovery to INLABS.
- **Days before 2026-08-03,** which are outside INLABS's ~120-day window.
- **The 98 held editais.** They are held by the page-proof rules, not by the listing (dry run of 2026-12-02: 0 captured). Two of those rules changed afterwards; see below.

## Page-proof changes (2026-12-02, approved by Bruno)

A read-only replay of the 96 held DOU editais that have INLABS text found two causes:
- **The closing phrase.** The proof required the article's last 12 words to be printed together. In INLABS (and on the article page) those words are usually the signatory's name, sometimes a short annex, and the printed page often sets them apart from the body, after the next act has begun. The phrase is never found, the proof moves to the next page, meets another act and holds the edital.
- **The page minimum.** The full-edital worker required at least two pages, so a one-page edital was held even when proven.

Changes:
- `daily_dou_page_scope.printed_scope` also closes the act on a page when the body is printed there up to its last words (unique anchors corroborate at least 90% of the body's words) and the words after the last anchor are printed on the same page as one phrase. Otherwise the old behaviour stays: the proof moves on to the next page.
- `daily_edition._capture` accepts one page for DOU captures; other sources still need two.

Measured with the same replay: 41 more editais are located (35 on one page, 6 on two), 21 were already located on one page, and 31 stay held (17 "does not establish its place", 9 overlapping pages, 3 ambiguous closures, 1 uncorroborated continuation, 1 fetch error). No edital located before was lost.

## Tables and signatures in print order (2026-12-02, approved by Bruno)

After the requeue, 37 DOU editais stayed held by the page proof. A read-only replay on release-20261202c attributes 22 of them to word order: INLABS reads a results table row by row ("1 Lucas dos Santos Dias 2 Carine…"), while the printed page often reads it column by column, and it sets the signature apart. The body is corroborated on the page, but the words after the last anchor are never printed as one phrase, so the proof moves to the next page, finds none of the act there and holds it.

Change: when the body is corroborated (the 90% rule above) and the remaining words are not printed as one phrase, `_displaced_closure` also closes the act if every remaining word, with its repetitions, is printed on the page after the body's corroborated words are taken out.

Measured with the same replay:
- 14 of the 22 are located (12 on one page, 2 on two). On 12 of them the next page carries none of the act's unique anchors; on the other 2 its anchors come from a neighbouring edital's opening.
- The 17 editais already captured on 2 to 10 pages close on the same page as before. The 72 one-page captures cannot change, because the rule only applies where the previous check failed.
- 8 stay held: 2 where the PDF splits a word ("c lassificacao", "confe f"), 2 with body corroboration just under 90%, and 4 long tables whose following pages have no unique anchors or meet a neighbouring edital.

Known weakness: neighbouring editais that end with the same words (2663 and 2664 of 2026-11-19, the same signatory on 434 and 440) can satisfy each other's tail check. No guard against this was added.

The other 15 holds stay held for other reasons: 10 near-identical editais printed side by side, 4 whose opening is not established, and 1 one-word overlap between pages (406/2026).

## Openings and page joins (2026-12-02, approved by Bruno)

The 5 holds left from the opening and join causes, as a read-only replay shows them:
- **53/2026 and 54/2026** (UFC retificações) repeat their own title in the body, so the first 8 words are not a unique anchor. The two copies differ at the twelfth word.
- **321/2026** (UFPR): the page prints the previous act's signature between the heading "EDITAL Nº 321/2026" and the body. The next 17 words are UFPR wording that other acts on the page share, so the first unique anchor is word 21.
- **332/DICS** (UNILA): the heading is extracted after the body and is followed by another university's text.
- **406/2026**: a lone "3" at the foot of page 39 equals the first word of item "3.2.2" at the top of page 40, so the last anchor of page 39 and the first of page 40 overlap by one word.

Changes in `daily_dou_page_scope`:
- **A longer opening anchor:** when the first 8 words repeat in the article, the opening phrase widens, up to 32 words, until no later copy matches it.
- **An interleaved heading:** on the first page, a heading of at least 4 words opens the act when it is printed once, at most 12 words before the article's next words, which run in order into the first unique anchor.
- **The page join** accepts an overlap of up to 2 words between consecutive pages; a longer one is still refused.

Measured with the same replay:
- 53/2026 and 321/2026 are located on one page.
- 406/2026 is proven across 23 pages (35 to 57) and closes on its literal phrase. It stays held, because a DOU capture takes at most 16 pages (`daily_dou_continuation.MAX_PAGES`).
- 54/2026 now passes its first page and fails on page 50, which prints 53/2026's heading; it joins the near-identical editais.
- 332/DICS stays held.
- The 103 captured DOU editais within INLABS's window replay unchanged. The 4 older ones have no INLABS text to replay.

## Page limit (2026-12-02, approved by Bruno)

`daily_dou_continuation.MAX_PAGES` rises from 16 to 32, so 406/2026 of 2026-11-12, proven on 23 pages, can be captured. The other limits a capture meets still hold it:
- **Bytes:** the INLABS section file (3.4 MB) and the 23 pages (5.0 MB) total 8.4 MB, under the 28 MiB `MAX_BYTES`.
- **Time:** captured editais fetched 10 pages in 3.6 to 5.3 seconds, far inside the 190-second acquisition deadline.
- **Catalog contract:** `official_wire` accepts up to 2,000 pages. The 8-page limit of `catalog.act_assembly` belongs to another path that daily editais do not use.

A read-only run of the real capture on 406/2026 gives 23 pages (35 to 57), closed on the literal closing phrase. An act that never closes is still refused once it reaches the limit, which is now 32 pages.

## Near-identical acts on the same pages (2026-12-02, approved by Bruno)

An issuer often prints a run of editais that differ only in a few words, for example 64, 65 and 66 of 2026-11-19 on pages 82 to 88. A unique anchor only had to be unique within the edital's own text, so the neighbour's copy of the shared wording matched it, and the page proof read an overlap or placed the edital on the wrong page.

Change: when the text comes from INLABS, `daily_dou_page_scope.unique_anchors` also receives the text of every other act in the same Section 3 file. A phrase another act contains is not an anchor, and the widened opening must also differ from every other act's text. Replay re-reads the same retained section file, so it recomputes the same index. The portal path (manifest version 1) is unchanged.

Measured with the real capture, read-only, on release-20261202f:
- 5 of the 11 held editais are located: 64 (pages 82–84), 65 (84–86), 66 (86–88) and 6 (88–89) of 2026-11-19, and 11 of 2026-11-24 (42–47).
- 5 others now prove their first page and fail on the next one, where the rest of a table prints in another word order: 223 and 227 (IFSP), 54/2026, 326/DICS and 37 (MTE). They belong with the table holds.
- 437 of 2026-11-24 stays held: its day-unique phrases appear on page 33 (words 0 to 516) and again on page 34 (223 to 442), which the proof cannot place.
- The 106 captured DOU editais within INLABS's window capture the same pages. Correction measured after release-20261202g: the page scopes (anchor offsets) of 9 of them changed, so `replay` refused their stored manifests until the fix in "Replay of manifests bound before section anchors" below.
- Cost: the largest Section 3 file of the last 40 days (2026-11-11, 2,529 acts, 817,000 words) adds about 4 seconds and 58 MB to a capture. The worker's limit is 512 MB and the acquisition deadline 190 seconds.

## Replay of manifests bound before section anchors (2026-12-02)

Release-20261202g anchors on phrases no other act of the section contains. A manifest bound earlier recorded the scopes found with phrases unique within the act alone, and for 9 of the 107 retained manifests those offsets differ, so `daily_dou_continuation.replay` (used by approval and the contest dossier) refused them as changed.

Change: `replay` first recomputes with the section rule; if that refuses a page or gives a different manifest, it recomputes once with the act-only rule (`capture_inlabs(..., section_anchors=False)`). The manifest must still equal one of the two exactly.

Measured by running `replay` on every captured DOU manifest whose bytes are retained in the dry-run cache (107; 4 version-1 manifests lack their cached article page):
- release-20261202f: all match except the 5 captured under g;
- release-20261202g: 9 refused as changed (744952004, 745215443, 745712549 and six INLABS-listed);
- with this change: all 107 replay.

Not fixed here (fixed below in "Replay of INLABS-listed manifests"): `replay` refuses every INLABS-listed manifest (52) before recomputing, because it checks the listing with `article_url` and the stored listing omits `id_materia`. The measurement above bypassed both checks for those 52.

## Tables printed in another order (2026-12-02, approved by Bruno)

Of the 15 DOU editais still held, 12 failed because a table or signature is printed in a different word order from the INLABS text:
- a word printed in two fragments, such as `v agas`, `c lassificacao`, `av aliacao` or `confe f`, so the closing check missed it;
- a classification table printed outside the anchored run of the page, so less than 90% of the body fell inside that run;
- a table continued on the next page column by column, so no 8-word phrase of it matched there.

Changes in `daily_dou_page_scope`:
- the closing checks count two adjacent fragments as the word they form when both are letters, one has at most 2 letters and together they have at least 4;
- a page closes the act when every article word from its first anchor to the end is printed on it;
- a page after the first with fewer than 4 anchors and no opening phrase closes the act when every remaining word (at least 12 printed whole) is printed on it. The act owns the shortest run of the page holding every remaining word printed whole.

Measured with the real capture, read-only, on release-20261202g:
- 12 of the 15 held editais capture: 2029846, 16/2026 (3 pages), 326/DICS, 223, 20/2026, 141/PROGESP, 54/2026, 2053239, 37, the edital of 27 November, 227 and 1/2026;
- still held: 437 (overlap), 332/DICS (opening not found) and 14/2026 (a table continued over several pages without anchors; only a closing page is accepted);
- the 111 captured DOU editais capture with page scopes identical to unpatched release-20261202g;
- maximum time per capture 4.0 seconds.

## Replay of INLABS-listed manifests (2026-12-03)

An act listed from the INLABS file (publication id `inlabs-<idMateria>`) has no portal article; its listing address is the page viewer of its first printed page. `daily_dou_continuation.replay` refused all of them: it checked the stored listing with `article_url`, which accepts only a portal article address, and the stored listing leaves out `id_materia`, which the capture checks against the publication id. Approval and the contest dossier both call `replay`, so neither could use these editais.

Change in `replay`:
- every listing passes the same identity check (`daily_dou_article.listing_identity`, split out of `article_url`);
- a portal listing still needs its exact article address;
- an INLABS-listed act needs a version 2 manifest. Its `id_materia` comes from the manifest's INLABS source, and the capture still checks that the publication id and the viewer address match it.

Measured by replaying every captured DOU manifest of the last 120 days whose bytes are in the dry-run cache, read-only on iaia:
- release-20261202h: 61 replay, 58 refused;
- with this change: 119 replay, 0 refused;
- 18 manifests could not be checked because the dry-run cache lacks one or two of their page files.

## The last three page-proof holds (2026-12-03)

The three DOU editais still held by the page proof each failed for a different reason, measured from their stored INLABS text and printed pages:

| Edital | Pages | Cause |
|---|---|---|
| 437 (746226303) | 33–34 | Edital 434, printed above it, sets in its own table eight words of 437's last table ("completo curso tecnico na area de biologia 01"). That lone phrase extended page 33 to word 516 of 519, so page 34, which prints words 223–519, looked like an overlap. INLABS lists 437 on page 33 only, but it continues on page 34. |
| 332/DICS (inlabs-24673247) | 34 | The PDF stores the heading "EDITAL Nº 332/DICS/DAP/PROGEPE, DE 26 DE NOVEMBRO DE 2026" after the body, its signature and about 200 words of other content, although it is printed 5.9 points above the body, in the same column. The proof found no opening before the closing phrase. |
| 14/2026 (inlabs-24672219) | 44–53 | The classification table fills page 46 column by column (ranks, then names), while INLABS reads it as "17 rodrigo nunes reis". Page 46 has no 8-word phrase, and only the last page may close an act without one. |

Changes in `daily_dou_page_scope` and `daily_dou_continuation`:
- **Displaced heading:** on the first page, the heading opens the act when it is printed once, the article's words from its end to the first anchor are printed in order right before that anchor, and its last line sits at most one line above the first of them, over the same column. The page envelope then also covers the heading. `printed_scope` receives the page's native words for this.
- **Lone phrase before the heading:** on the first page, a phrase printed before the heading, with no anchor of the next or previous phrase, that reaches past every other anchor of the page is ignored when the page does not close the act without it.
- **A page between placed pages:** a page after the first that neither places nor closes the act, but whose words are at least half the act's remaining words, is held until the next page places the act, at most 2 pages in a row. The join then corroborates the gap with those pages' words too (90%, as before), at least half of each held page's words must be the act's words in the gap, and each held page owns the article words between the two placed pages.

A first attempt dropped every anchor printed before the heading. It changed 14 of the 137 stored manifests, because the PDF often stores body text before its heading (745768821 stores article words 87–391 first), so it was narrowed to the lone-phrase rule above.

Measured read-only on iaia with release-20261203a and the changed modules:
- the three editais capture: 437 on pages 33–34, 332/DICS on page 34, 14/2026 on pages 44–53 with page 46 between placed pages; each replays its manifest; at most 3.1 seconds per capture;
- every captured DOU manifest of the last 120 days replays unchanged from production storage: 72 INLABS-listed and 65 portal-listed, none refused.

## Catalog-side deployment (2026-12-03)

Approval and the enqueue to the catalog already run in the full-edital worker, on release-20261203a. Three other parts refused INLABS editais:

| Part | Container | Change |
|---|---|---|
| Delivery sender | `dentro-autopreview24-catalog-deliver-1` | overlay `deploy/overlays/official_wire-28ce5ba9-inlabs.py` over `official_wire.py` |
| Catalog receiver | `dentro-autopreview24-api-1` | the same overlay over `/opt/catalog/official_wire.py` |
| Contest dossier | `dentro-signed-dossier-dossier-daily-1` | swapped to release-20261203a; its 4 overlays were older committed versions the release contains |

- **Why an overlay for the sender and receiver:** both run `official_wire.py` of 28ce5ba9 (2026-11-18). The overlay is that file plus only the INLABS locator, so every payload they accepted stays accepted. The release's own file imports `rebuild.delivery.contract`, which the receiver's image lacks. The full redeploy (runbook stage 3) replaces the overlay.
- **Why a swap for the dossier:** its tree lacks `rebuild.core`, `inlabs_listing` and `range_inlabs`, which the new DOU modules import.
- **How:** `swap_release.py apply NAME - --overlay SRC:DEST` for the overlays and `apply NAME RELEASE` for the dossier. Each kept the old container (`…-pre-release-20261203T1051…` to `…T105334`) and its spec, so `rollback NAME` restores it. The overlay file is `~/dentro-releases/overlays/`, read-only.

Checked after the change:
- the backport passes the 15 wire tests of 28ce5ba9 and the INLABS case, and imports in the receiver's image;
- the receiver answers `/api/health` with 200, and the sender polls it (outbox empty, acknowledged through 803);
- the dossier worker logs `idle`, as before (78 `partial` and 1 `event_resolved` dossiers in its queue). That proves startup, not a dossier build;
- every captured DOU manifest of the last 120 days replays from production storage on the release, as the dossier reads it: 72 INLABS-listed and 65 portal-listed, none refused.

Not changed: no INLABS edital is approved yet, so none has been delivered.

## The fourteen rule holds (2026-12-03)

Of the 46 DOU editais held on 2026-12-03, a read-only capture on release-20261203b found:
- 4 that capture as they are (three page timeouts and Edital 99); they were requeued and captured;
- 26 from 2024-10-11 and 2025-05-14, older than the INLABS window, which need the open-data reader;
- 2 ambiguous INLABS links (two UFC editais with the same title on page 49 of 2026-11-19);
- 14 held by a proof rule, measured from their INLABS text and printed pages:

| Rule | Editais | Cause |
|---|---|---|
| Unique closing phrase | 1.263/UFRJ, 9/UFS, 77/MPU, TRF6 of 27/11, 204/UnB | The last 12 words also sit earlier in the act: a signature that repeats the heading, two lists that end with the same row, a table row repeated 27 times. |
| Place on the page | 44 and 45/UFRGS | Both on page 99 with the same ending; 44's ending, printed above 45's heading, ended 45 before its first word. |
| Issue, date, section and page | 18/2026 MAPA | It starts on page 1, the section's cover, whose masthead names the issue after the year and city and prints the section as a figure. |
| Continuation | 10/UFRA, 1/CESCON/UFOPA, 30/INPA, 7/UFGD | Table rows printed in another order than INLABS reads them, inside the run the page's anchors span: 58% to 86% of the gap was in the page tails, 100% on the two pages. |
| Overlap | 2/PROGEP/UFMT | Page 89 prints again the last 137 words of page 88 (the end of Anexo X and all of Anexo XI), which INLABS holds once. |
| Word boundary | Específico 13/CNU | 146,041 words on pages 59–116, over the limits of 60,000 words and 32 pages. Left held, then the limits were raised (below). |

Changes in `daily_dou_page_scope`, `daily_dou_continuation` and `range_dou_pages`:
- **Closing phrase:** the act's shortest ending of at least 12 words that the act holds once, up to 64 words (204/UnB needs 43). When another act of the section ends the same way, the ending grows until it differs; when no ending up to 64 words differs, the act's own ending stands, as before. The page finds it by its letters between printed word boundaries, because INLABS can join two printed lines into one word ("RepúblicaPresidente" in 77/MPU).
- **Cover page:** on page 1 the masthead may read "… IMPRENSA NACIONAL … Ano CLXIV Nº 220 Brasília - DF, terça-feira, 24 de novembro de 2026"; the authenticity code must still name journal 530, the date and the page. The masthead is the first four non-blank lines.
- **Table rows inside the anchored run:** when the page tails do not print 90% of the gap between two placed pages, the words of both pages that their placed intervals do not need may, at the same 90%.
- **A block repeated across a page break:** an overlap of at least 8 words is accepted when exactly those words end the left page's placed run and open the right page's, and the right page goes on. Shorter overlaps are still refused. `literal_proof` then finds a literal of that block on two pages and refuses it.
- **A table closing over held pages:** when held pages, with the last placed page's words after its placed run, print every remaining word, the last held page closes the act; each held page owns the words from the last placed page to the end (18/2026 MAPA, pages 3 and 4).

Measured read-only on iaia with release-20261203b and the changed modules:
- 13 of the 14 capture and replay their manifests; the CNU act stays held for its size;
- every captured DOU manifest of the last 120 days replays unchanged from production storage: 75 INLABS-listed and 69 portal-listed, none refused.

## Limits for the longest act (2026-12-03)

Edital Específico 13/CNU of 2026-11-26, a results list, has 146,041 words on 58 printed pages (59–116). The act limit rises from 60,000 to 160,000 words and the page limit from 32 to 64. The other limits already fit it, measured read-only on iaia:

| Limit | Value | The act |
|---|---|---|
| PDF bytes of one act | 28 MiB | 10.6 MiB |
| Native words per page | 12,000 | at most 4,046 |
| Stored artifacts | 100 bodies, 80 MiB | 59 bodies, 13.3 MiB |
| Stored manifest | 128 KiB | about 63 KB |
| Capture deadline | 190 s | 7.5 s of processing plus the page fetches (about 34 s measured) |
| Worker memory | 512 MiB | peak 340 MiB for capture and replay, run under a 512 MiB limit |

The act's text and native words stay in memory for the review and are not stored. Every captured DOU manifest of the last 120 days still replays with the raised limits.

## The four holds of 2026-12-03

Four editais published on 2026-12-03 were held on their first page:

| Edital | Pages | Cause |
|---|---|---|
| 175/PROGEP/UFMS | 120 | The PDF stores the centred heading after the closing phrase. Its first word starts right of the body's first word, so the column check for a heading stored after the body refused it. |
| 61 and 62/UFCA | 91 | Two 150-word acts that differ only in heading and table row. Every shared phrase anchors nothing, and the page prints the table in another word order, so only the heading anchored and the closing phrase is not printed. |
| Abertura 2/IFG | 50–74 | A summary table on page 50 lists the exam cities in the order clause 16.1 names them, 18,935 words later. Those 11 words placed page 50 up to word 18,946, and page 51 then ran backwards. |

Changes in `daily_dou_page_scope`:
- **Heading stored after the body:** the heading must still overlap the body's column. The column is now the body's first line through its first anchor phrase, not only its first word.
- **A short act with a sibling:** on the first page, when only the heading anchors, the page closes the act if the words printed from the heading on, as many as the act has, are exactly the act's words in any order.
- **Anchors beyond one page:** a page keeps the most anchors that fit within twice its printed words of the article; the others are taken as coincidence. Twice, not once: 223/2026 of 2026-11-17 already places 1,904 article words on a page of 1,603, and its stored manifest must still replay.

Measured read-only on iaia with release-20261203e and the changed module:
- all four capture and replay their manifests (1, 1, 1 and 25 pages); Abertura 2/IFG also under the worker's 512 MiB limit;
- every captured DOU manifest of the last 120 days replays unchanged from production storage: 95 INLABS-listed and 76 portal-listed.

## Verification

1. **Unit and database tests** for L1 and L2: the listing replay, the no-double-count rule, the capture of an INLABS-only edital, and the refusal of a changed or missing section file.
2. **Full suite;** the outcomes must stay as they are.
3. **Blind run on iaia** over 2026-11-26 to the last complete day. It starts only from the INLABS files, with no example editais as input. It reports separately:
   - acts listed per day and section;
   - edital candidates;
   - editais captured, held and the hold reasons;
   - gaps (days not complete, unparsed files).
4. **Coverage check:** for 2026-11-16 to 11-25, where both listings exist, every portal edital candidate must have an INLABS counterpart, through `inlabs_link`. This measures whether the INLABS filter misses editais the portal path found.

## Rollout

New release tag, then:
1. migration 0184 adds `dentro_iaia_inlabs_listing_read`;
2. the reader container is replaced, because L1 runs inside it; its next pass lists every complete day in its window;
3. the VPS catalog receiver runs the release with the L3 contract change before the first INLABS edital is approved;
4. the full-edital worker is started with `--inlabs-bodies`, through the swap tool.
