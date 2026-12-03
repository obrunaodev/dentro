# DOU through INLABS — reader design

**Status:** design for Bruno's review, 2026-11-30; its checks A–E ran on iaia the same day (section 5). Nothing is implemented. It replaces the DOU article-page fetch that stopped working (the page viewer still works, check A), and it feeds both concursos and the [fomento](fomento-domain.md) branch.

## 1. Why

On 2026-11-30 the DOU site's firewall answered every article request (`www.in.gov.br/web/dou/-/<slug>`) from iaia and from the Mac with a 247-byte "Request Rejected" page. Dentro needs the article text to prove a DOU edital: it matches the article's words against the printed pages. Since about 2026-11-25 no new DOU edital has been captured or held. The daily listing (`/web/guest/leiturajornal`) still works. Dentro does not try to get past the firewall (fomento spec, principle 5).

**INLABS** (`inlabs.in.gov.br`) is the Imprensa Nacional's own channel for automated access to the complete DOU, free since 2020-01-01, with official download scripts (`github.com/Imprensa-Nacional/inlabs`). Bruno registered an account on 2026-11-30.

## 2. What INLABS provides (verified 2026-11-30)

Verified by reading the portal and its help page while signed in, and by downloading `2026-11-25-DO3.zip` on iaia with the official method:

- **Per day and section** (DO1, DO2, DO3 and extra editions DO1E/DO2E/DO3E):
  - a ZIP of XML, one file per act plus the act's images (`2026-11-25-DO3.zip`: 2,646,934 bytes, 1,956 files, for example `530_20261125_23350309.xml`);
  - the **signed** PDF of the full printed section (`2026_11_25_ASSINADO_do3.pdf`: 42 MB; DO1 44 MB, DO2 14 MB).
- **Access:** POST `email`/`password` to `https://inlabs.in.gov.br/logar.php`, which sets `inlabs_session_cookie`; then GET `https://inlabs.in.gov.br/index.php?p=YYYY-MM-DD&dl=YYYY-MM-DD-DO3.zip` (or `&dl=YYYY_MM_DD_ASSINADO_do3.pdf`). The official scripts send the header `origem: 736372697074` (hex for "script").
- **Timing and window:** files appear from 10:00 Brasília time; the portal keeps about the last 4 months (folders from 2026-07-29 on 2026-11-30). Older days are in the open-data collections.
- **The XML of each act** (data dictionary on the help page, and the sample): `article@id`, `@idMateria`, `@pubName` (DO3), `@artType`, `@pubDate` (dd/mm/aaaa), `@editionNumber`, `@numberPage`, `@pdfPage` (the certified page viewer URL), `@artCategory` (the full issuer path), `@highlightType` (can be "Concurso Seleção"), and `body/Identifica`, `Data`, `Ementa`, `Titulo`, `SubTitulo`, `Texto` (the full text, title to signature).
- **What it says about itself:** the XML is "experimental" and does not replace the certified version (the signed PDF).

**Two findings that shape the design:**
1. **The IDs differ.** INLABS's `idMateria` is an 8-digit number (`23350309`). Dentro identifies a DOU act by the number at the end of its portal slug (`629395386`). They are separate numbering systems.
2. **INLABS can lag.** In the morning of 2026-11-30 its newest day was 2026-11-25; by the evening it had 2026-11-26, 11-27 and 11-30 (check E). Days can arrive late, so the reader must tolerate missing days and fill them in later.

## 3. Design

### 3.1 A new acquisition reader: `rebuild/listings/range_inlabs.py`

A platform reader, like the others, and free of concurso and fomento terms (layer `acquisition`).

- **When:** once a day after 10:00 Brasília time, and again on later days for any day not yet published, until it appears or ages out of the window.
- **What:** for each day and section, the XML ZIP and the signed PDF. DO3 first (concursos and most calls); DO1 and DO2 as decided in section 6.
- **How:** one login per run with the account in a Docker secret (`/run/secrets/inlabs`, mounted from `~/dentro-secrets/inlabs`, never logged), the `origem` header as in the official scripts, one download per file, sequential, and no download of a file whose digest is already stored. A firewall page, a missing file or a failed login is recorded per day and section with its reason (the existing `EventUnavailable` path), not retried with a different identity.
- **Storage:** both files by digest in the existing content-addressed store, with a receipt (URL, time, size, digest) and a checkpoint row per day and section, in the style of `range_store`.
- **Parsing:** each XML act becomes a normalized row with the fields of section 2, its own digest, and the digest of the ZIP it came from. Malformed acts are kept as unparsed with a reason; nothing is dropped silently.

### 3.2 Linking INLABS acts to Dentro's DOU identities

Existing records (listings, the 37 captured and 98 held editais, the catalog) use the portal ID. The daily listing still works and carries the same fields as the XML, from the same editorial system: `pubName`, `editionNumber`, `numberPage`, `artType`, the issuer path (`hierarchyStr`) and the title. So each listing row is linked to the INLABS act with the same **date, section, edition, page, issuer path and normalized heading**.

- A link is recorded only when exactly one act matches; ambiguous or missing matches are recorded as such, never guessed.
- **Whole excerpt (2026-12-03):** when the excerpt's first 20 words still match several acts, the whole excerpt, without its last word (the portal cuts it mid-word), must match the start of exactly one. Two UFC addenda titled "EDITAL DE 18 DE NOVEMBRO DE 2026" on page 49 of 2026-11-19 first differ at word 25. Decided again read-only over the 16 stored days, the rule links 691 of the ambiguous rows and changes no linked row.
- New records keep the portal ID when a link exists, so nothing downstream changes its keys. An act with no listing row (for example when the listing fails) gets an INLABS identity (date + `idMateria`) and can be linked later.
- The link rate is measured on real days before anything depends on it (section 5, check B).

### 3.3 The proof, with INLABS text

Dentro's proof stays the same: an act's text is located on consecutive printed pages by unique word sequences (`daily_dou_page_scope.printed_scope`), and the printed pages are the authority. Check A showed the page viewer still works, so **only the text source changes**:

| Input | Today | With INLABS |
|---|---|---|
| Act text | the article page (`daily_dou_article.read_article`) — now refused | the `Texto` of the act's XML parts, joined by `idMateria` in page order (check C: identical words) |
| Printed pages | one PDF per page from the page viewer (`range_dou_pages.capture_page`) | **unchanged** |

- **Evidence:** the manifest records the INLABS ZIP's digest and the XML parts' file names and digests in place of the article receipt. A new manifest version (`version: 2`) is added; `replay` keeps accepting `version: 1`, so every record made so far still replays.
- **The signed section PDF** is a second source of the same printed pages (check D: page *n* is printed page *n*). It is downloaded only when the viewer fails for a page, and checked with the same `_verify_page`. It is not required for the first release.
- **Where it plugs in:** `daily_dou_continuation.capture` (full editais) reads the act text from the INLABS store instead of the article page. Its page capture and matching code do not change. `daily_qualification` (single-page intake) does not read the article page and needs no change. Two other modules read article pages and are broken by the same refusal: `listings/range_dou_authorizations.py` and `catalog/legacy_edition_evidence.py`; they move to the INLABS text the same way.

### 3.4 Consumers

- **Concursos:** the edital workers read DOU days from INLABS as soon as they exist. New DOU editais are captured again.
- **Held editais:** those from 2026-07-29 onward are within the window; they can be re-run against INLABS sources, and the measurement of GPT's `daily_dou_page_scope.py` draft can finally run on real data.
- **Fomento:** step F4 gets the full text of DOU calls, not only the listing excerpt.
- **Later (refactor phase 4.6):** INLABS's XML could also replace the separate daily listing, which would merge Dentro's two DOU intakes on one source.

## 4. Gaps and failure modes

| Case | Behavior |
|---|---|
| INLABS has not published a day yet | the day is "awaiting INLABS" on *Cobertura*; the reader retries daily; after a set number of days it is flagged for Bruno |
| A file is missing or a download fails | recorded with its reason; the day stays incomplete; nothing downstream treats the gap as "no acts that day" |
| Login fails | the reader stops and reports it; the credentials are never printed |
| The page viewer stays reachable | it remains a fallback for single pages when INLABS lags (check A) |
| A day older than the window is needed | the open-data collections, as a separate, later reader |

## 5. Checks before building — results of 2026-11-30

Run on iaia with `tools/inlabs_checks.py` (through `tools/inlabs_checks.sh`), in `dentro-documents:50f11e5` with the `release-20261129` tree, using Dentro's own page check, tokenizer and article parser. Reports: `~/dentro-inlabs-sample/inlabs-checks-20261130T*.json` on iaia.

- **A. The page viewer is not refused.** One request for DO3 page 21 of 2026-11-25 returned a 192,143-byte PDF that passed `_verify_page`. Only the article pages (`/web/dou/-/<slug>`) are refused. **Consequence:** Dentro's printed-page evidence still works as today; INLABS is needed for the text only.
- **B. Links: 96.5% unique.** Of 2,947 listing rows for 2026-11-25: 1,730 linked by section, edition, page and heading; 545 by type and issuer; 570 by the listing excerpt matching the start of the XML text; **85 ambiguous** (2.9%: the same heading and the same opening on one page, such as several "Despacho" or "Pauta de julgamento"); **17 with no act** (0.6%), all in the DO1 extra edition, which INLABS did not have for that day (its download answered a 247-byte HTML page instead of a ZIP). INLABS uses `DO2E`/`DO3E` with edition `221-A` where the listing says `DO2_EXTRA_A`; section family plus edition links them.
- **C. The text is the same, word for word.** For the 4 captured editais inside the INLABS window, the article text and the XML text are identical once INLABS's parts are joined: a long act is split into several XML files with the **same `idMateria`**, one per printed page range (for example pages 128, 130 and 132). Every 8-word anchor of every article is in the XML (16,439 of 16,439 for the longest). The other 4 captured editais are from 2024–2025, outside the window.
- **D. Signed PDF pages map one to one.** All 216 pages of `2026_11_25_ASSINADO_do3.pdf` carry their own page number's authenticity code; 215 pass the full masthead check, and page 1 (the front cover, with a different masthead) carries code page 1.
- **E. No lasting lag.** On the evening of 2026-11-30, INLABS had 2026-11-26, 11-27 and 11-30 (11-28 and 11-29 were a weekend). The earlier gap was temporary; same-day availability is confirmed for 2026-11-30.

## 6. Decisions for Bruno

1. **Which files to keep:** the XML of every section and extra edition (about 6 MB/day, roughly 130 MB/month) is the proposal. Signed PDFs only as a fallback when the page viewer fails, not daily.
2. **The account:** INLABS is registered to Bruno's personal e-mail. A dedicated Dentro address would separate it from personal mail; the account can stay as it is for now.
3. **Contacting the Imprensa Nacional** about the lag (check E) and the refused article pages, through its Central de Atendimento.

## 7. Implementation steps

Each step keeps the concurso suite, the layer test and the catalog compare as they are (refactor gates a–c), and ships with tests.

| Step | What | Done when |
|---|---|---|
| I0 | Checks A–E | **done 2026-11-30** (section 5) |
| I1 | `range_inlabs` reader and its tables: login, download, storage, checkpoints, XML parsing, parts joined by `idMateria` | **done 2026-11-30**: `rebuild/listings/range_inlabs.py`, migrations 0177–0180, 12 tests against PostgreSQL; full suite 317 modules, 280 passed, the same 37 known failures |
| I2 | Linking to portal IDs: heading, then type and issuer, then excerpt; ambiguous rows left unlinked | **done 2026-11-30**: `rebuild/listings/inlabs_link.py`, migrations 0181–0183, 11 tests; the committed code on the real 2026-11-25 listing and ZIPs links 2,845 of 2,947 rows (96.5%; Section 3: 1,892 of 1,949, 97.1%, the rest ambiguous extracts and notices, no concurso edital); full suite 318 modules, 281 passed, the same 37 known failures |
| I3 | Manifest v2 with the INLABS text; `replay` accepts v1 and v2 | **done 2026-11-30**: `capture_inlabs` in `daily_dou_continuation.py`, sharing the printed-page proof with `capture`; the same edital captured both ways gives identical pages, scopes and text; v2 replays from stored bytes only; full suite 319 modules, 282 passed, the same 37 known failures |
| I4 | `daily_dou_continuation`, `range_dou_authorizations` and `legacy_edition_evidence` read the INLABS text | **part 1 done 2026-11-30**: the full-edital worker (`daily_edition`, run with `--inlabs-bodies`) captures linked DOU editais with `capture_inlabs`, waits without spending attempts while INLABS may still publish, and falls back to the article page outside INLABS's reach; full suite 320 modules, 282 passed, 38 failed (the 37 known plus the 21:00–24:00 clock test). **Still open:** `range_dou_authorizations` and `legacy_edition_evidence` (their own proof formats), and the dry run of the held editais, which needs the reader running on iaia first |
| I5 | Deploy: reader in its own compose project on iaia, secret mounted, edital workers on the new release | a week of daily days read, gaps shown on *Cobertura*, new DOU editais captured |
