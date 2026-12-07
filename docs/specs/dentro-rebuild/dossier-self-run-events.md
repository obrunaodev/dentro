# Dossier events for self-run concursos — plan

**Status:** design approved by Bruno, 2026-12-04 (decisions below). Steps 1–4 deployed (release-20261204a, release-20261206a, release-20261207a); step 5 measured and step 6 requeued on 2026-12-07 (below). All six steps done.

## Why

A dossier is built in two stages. **Event resolution** (`dossier_events`, container `dentro-official-annexes-events-1`) proves which organizer page belongs to an approved opening and stores `{organizer, id, url, title, receipts}`. **Inventory** (`dossier_inventory`, container `dentro-official-annexes-inventory-1`) then reads that page with an organizer-specific reader and downloads the listed documents (edital, retificações, resultados, convocações). Both stages know only two organizers, Cebraspe and IBGP (`organizer_route`, `initial_routes`).

On 2026-12-04 the dossier queue held 84 contests: 2 resolved and 40 stopped at `organizer_destination_missing`. Grouped by the organizer site their approved edital links to (read-only, from the stored resolution proofs):

| Organizer | Contests |
|---|---|
| The issuer itself: Unimontes (27 department editais 01–27/2026), UFU (1), IFMG 374/2025 (1) | **29** |
| FGV | 2 |
| Consulplan, Selecon, AOCP, Vunesp, Gestão de Concursos, Evo, Império, Inepam | 1 each, 8 |
| Unknown (PBH Secretaria Municipal de Educação; links only to tse.jus.br) | 1 |

A self-run concurso has no banca to find: the institution publishes the edital and every later document on its own concurso portal. A path for that case unblocks 29 of the 40; any single banca reader unblocks at most 2.

## The portals (surveyed 2026-12-04, one plain request per page, from outside iaia)

- **Unimontes, `concurso.unimontes.br`:** WordPress, server-rendered. One page per department (for example `/departamento-de-ciencias-da-computacao/`) and an aggregate `/editais-recentes/`, each listing every edital with its retificações, Ato Complementar and results as plain links to PDFs under `/wp-content/uploads/YYYY/MM/`. Title and date are only in the link text ("4ª Retificação – Edital 01 – Publicada em 06 de novembro de 2026"). The approved source of each of the 27 contests is itself one of these PDFs, so the listing page links the exact approved document. `/inscricoes-encerradas/` lists closed editais as plain text without links, so an edital may leave `/editais-recentes/`; the department pages are the stable home.
- **IFMG, `portal.concursos.ifmg.edu.br`:** server-rendered. Listing at `/edital`, one page per concurso at `/edital/ver/{id}` (374/2025 is `/edital/ver/47`, heading "Concurso Público - TAEs 374/2025"). An "ARQUIVOS DISPONÍVEIS" table gives date, title and a download link `https://concursos.ifmg.edu.br/arquivo.php?file=edital/1/47/{hash}.pdf`; the file name is opaque. The approved source is the DOU article, which the portal does not link; the edital text names the portal ("disponíveis no portal do IFMG, no endereço https://portal.concursos.ifmg.edu.br…").
- **UFU, `portalselecao.ufu.br`:** the home page answered 200 with an empty body. Structure unknown; it may need a browser.

## Proposed design

A new organizer kind, `institution`, resolved only through a **reviewed institution portal entry** in the existing directory configuration (`read_directories`: `issuer`, `root`, `scope`, `reader`). The review of that entry is the human check that the portal belongs to the issuer; the code never infers ownership from a domain name.

**Event resolution (`dossier_event_directory`):** for an opening whose issuer has a portal entry with a self-run reader, the reader reads the configured page and returns one event or a pending reason:

- `unimontes` reader — the department page in `scope` that contains the edital's group. The event is the edital: id `"{number}/{year}"`, url the department page. It resolves only when the page links the opening's exact approved document (same URL as `expected.gazette`, the backlink rule `_institution_edges` already applies to directory pages) and exactly one group carries that edital number.
- `ifmg` reader — the `/edital` listing. It resolves only when exactly one entry names `{number}/{year}` and the issuer, its `/edital/ver/{id}` page repeats them in the heading, and the approved edital text links the portal host (a printed referral, as the IBGP rule requires a printed authority). The id is the portal's `{id}`.

**Inventory (`dossier_manifest`):** `initial_routes` gains one tab per self-run reader. Unimontes: the links of the edital's group, each with its title and publication date read from the link text. IFMG: the rows of "ARQUIVOS DISPONÍVEIS", date and title from the row, the `arquivo.php` link as the target. Downloads keep today's rules: PDF (or reviewed HTML) media, digest stored, the parent page recorded.

**Strongest alternative considered:** a generic "institution site" reader that follows any link from the approved source into the issuer's own domain. Rejected because a domain match is not proof of ownership (shared hosting, municipal portals run by vendors), and because the documents on these sites are told apart only by link text whose shape differs per site.

## Decisions (approved by Bruno, 2026-12-04)

1. **What proves a self-run event:** a reviewed portal entry **plus** either the exact approved document linked from the event page (Unimontes) or a unique number-and-issuer match with a printed referral from the approved edital (IFMG). A domain match alone never does.
2. **Unimontes event granularity:** one event per edital, matching one contest per edital.
3. **UFU:** left pending until its portal is checked with a browser; no browser-rendered reader in this work.

## Prerequisites found while planning

- **The dossier workers run an older checkout.** `dentro-official-annexes-events-1` and `-inventory-1` mount `~/dentro-retained-originals.CRe6Ihpl/worker-v2` (started 2026-11-26), not a release, with `act_snapshots_evidence.py` mounted over it from another directory. Their `dossier_replay`, `dossier_queue`, `edition_catalog` and `legacy_edition_store` differ from release-20261203f. They must move to a release (with the overlay's content reconciled) before any new reader can run.
- **No directories are configured.** The events worker starts without `--directories`, so the existing directory path never runs in production. The portal entries need a reviewed configuration file mounted read-only.
- **Partial rows do not retry.** All but 3 of the 40 are `partial`; after deployment they need a manual requeue with a backup, like the intake requeues.

## Reviewed portal entries (step 2)

`rebuild/listings/dossier_event_directories.json` ships in the release and is passed to the events worker with `--directories`. Each entry's `issuer` is the exact issuer string of the approved openings. Ownership evidence, checked 2026-12-04:

- **Universidade Estadual de Montes Claros → `https://concurso.unimontes.br/`** (reader `unimontes`). The university's own `https://unimontes.br/editais/` links `https://concurso.unimontes.br/`, and the approved source of all 27 contests is a PDF under `concurso.unimontes.br/wp-content/uploads/`.
- **Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais → `https://portal.concursos.ifmg.edu.br/`**, root `/edital` (reader `ifmg`). The institute's own `https://www.ifmg.edu.br/portal/concursos` links `https://portal.concursos.ifmg.edu.br/`, and the stored resolution proof of edital 374/2025 has a printed referral to that host.

Until steps 3–4 added the readers, a contest whose issuer has a self-run entry stopped at `institution_reader_pending`, without requesting anything from the portal, instead of `organizer_destination_missing`.

## The Unimontes reader (step 3)

`rebuild/listings/dossier_unimontes.py`, called from `self_run_event` in `dossier_event_directory` when the opening's issuer has the `unimontes` entry. It makes two requests: the portal home (`root`) and one department page.

- **Which department page.** The approved editais print only `https://concurso.unimontes.br/`, so the reader takes the department from the edital's own heading ("… DA UNIVERSIDADE ESTADUAL DE MONTES CLAROS DEPARTAMENTO DE EDUCAÇÃO O Reitor …"). The heading, up to "O Reitor", is compared without spaces against the home page's body links whose text starts "Departamento de": PDF extraction splits words ("COLETIV A"), and two home links point outside the `/departamento-…/` pattern (Saúde Mental's link is a commission page; Clínica Médica is `/departamento-de-clinica-cirurgica-2/`). When one name contains another (Educação, Educação Física e do Desporto), the longer one wins. Anything but exactly one department is `institution_department_unidentified`, before any department page is requested. The page URL always gets its trailing slash: the home links Educação Física without it and the portal answers 301.
- **What proves the event.** The department page must link the opening's exact approved PDF (`expected.gazette`) exactly once (`institution_opening_backlink_missing` / `_ambiguous`), and that row's text must name the opening's own edital number and year (`institution_opening_label_mismatch`). Choosing the department by name is only the route; the backlink is the proof.
- **Which rows belong to the edital.** The page's list items that link an upload (`/wp-content/uploads/`), in page order, across all lists: the run that ends at the opening row, extended upward until a row names another edital. Pages list newest first, and one list can hold two concursos: Ciências Agrárias lists edital 07/2026, then the results of an earlier concurso (documents dated 2025 with no edital number, then "Edital 03/2014"), all below the 07 opening. Clínica Médica splits edital 24 over two lists. Rows without an edital number above the opening (a commission portaria) stay with it.
- **The event.** `{organizer: 'institution', reader: 'unimontes', id: '{number}/{year}', url: department page, title: department name, receipts: [home, department page]}`. The source registry records it as an `orgao` route, as `record_event` already does for institution-hosted events, not as `banca`.
- **Inventory.** `initial_routes` gives `parent_references` and one `documents` tab. The tab re-reads the department page, applies the same proof and row rule, and lists each row with its text as title and its single printed date as `listed_on` ("Publicada em 06 de novembro de 2026", "em 22/12/2025"; none when the row prints no date). PDF links on `concurso.unimontes.br` or `unimontes.br` are downloaded; any other host is a gap (`unqualified_attachment_host`), as is a non-PDF link.

All 27 department pages, saved 2026-12-06, link their approved edital; the tests use verbatim list fixtures of the home page and four department pages (`rebuild/listings/fixtures/unimontes/`).

## The IFMG reader (step 4)

`rebuild/listings/dossier_ifmg.py`, called from `self_run_event` when the opening's issuer has the `ifmg` entry. It makes two requests: the listing (`root`, `/edital`) and one concurso page.

- **Printed referral first.** The approved source is the DOU article, which links nothing, so the edital text itself must print the portal host (`https://portal.concursos.ifmg.edu.br`). Edital 374/2025 prints it 35 times ("disponíveis no portal do IFMG, no endereço https://portal.concursos.ifmg.edu.br/"). Without it the contest is `institution_portal_referral_missing` and nothing is requested.
- **Which concurso.** The listing holds every concurso and selection of all campuses in one page (186 on 2026-12-06, from 2024 to 2026, in five tabs: futuros, abertos, andamento, encerrados, suspensos). Each card prints a label ("Concurso Público - TAEs - 374/2025"), the entity ("INSTITUTO FEDERAL DE MINAS GERAIS", or a campus) and a link to `/edital/ver/{id}`. The card must name exactly the opening's number and year; numbers are compared as integers, and a longer number is never read as a shorter one (101/2026 is not 01/2026). Numbers repeat across campuses (two selections are 01/2026), so a number on more than one card is `institution_opening_ambiguous`; none is `institution_opening_unlisted`. The entity is not compared: the portal entry is the reviewed proof that every card belongs to the institute, and the DOU issuer string ("Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais") never appears on the cards.
- **The concurso page.** Its single heading must name the same number and year ("VER Concurso Público - TAEs 374/2025 INSTITUTO FEDERAL DE MINAS GERAIS"), else `institution_opening_label_mismatch`.
- **The event.** `{organizer: 'institution', reader: 'ifmg', id: <portal id, 47>, url: concurso page, title: its heading, receipts: [listing, concurso page]}`, recorded in the source registry as an `orgao` route like Unimontes.
- **Inventory.** One `documents` tab re-reads the concurso page, checks the heading again, and lists the rows of the "ARQUIVOS DISPONÍVEIS" tab (`#arquivos`) in page order, newest first: the title from the row text and `listed_on` from its date badge (31/10/2025). The "vagas" tab uses the same row markup and is excluded. A row is downloadable only when it links `https://concursos.ifmg.edu.br/arquivo.php?file=edital/{entity}/{this concurso's id}/{32-hex}.pdf`; another concurso's file or another host is `unqualified_attachment_host`, a non-PDF file `unsupported_attachment_format`. Edital 374/2025 lists 39 rows, all PDFs, from the edital (13/05/2025) to the consolidated DOU version (31/10/2025).
- **Downloads.** `arquivo.php` answers each file with a 302 to a ten-minute signed URL for the same object in the institute's S3 bucket (`https://s3.sa-east-1.amazonaws.com/cdn.concursos.ifmg.edu.br/edital/…?X-Amz-…`); the unsigned bucket URL answers 403. The inventory downloader follows that one redirect only when the object path is exactly the `file=` path and the query holds exactly the seven `X-Amz-*` signature parameters; any other redirect stays `inventory_attachment_redirect_unverified`. The stored `final_url` keeps the signed URL, which expires ten minutes after it is issued.

The tests use a verbatim listing excerpt (the tab structure and six cards, including both 01/2026 selections and 101/2026) and the concurso page's heading, files tab and vagas tab, saved 2026-12-06 (`rebuild/listings/fixtures/ifmg/`).

## Blind measurement (step 5, 2026-12-07)

Release-20261207a resolved every contest of the dossier queue from its stored approved opening and the release's reviewed directories, read-only on iaia (a read-only container whose database transaction is rolled back; documents tabs listed, nothing downloaded). The expected answers were written before the results were read and are kept outside the discovery inputs: for each Unimontes edital, the one department page saved on 2026-12-06 that links its approved PDF; for IFMG, `/edital/ver/47`; for UFU, pending (decision 3).

| Contests | Result |
|---|---|
| 27 Unimontes | resolved to the expected department page and edital id; every documents tab lists the approved PDF, 5–11 rows, no gaps |
| 1 IFMG 374/2025 | resolved to `/edital/ver/47`; 39 rows, no gaps |
| 1 UFU 123/2026 | pending, `organizer_destination_missing` (no portal entry) |
| Wrong matches | none; no contest outside the 29 resolved to an institution event |

The other 55 contests are unchanged from the step-4 measurement except two that moved between `transport_TimeoutError` and `approved_act_body_changed`, the same source-fetch noise seen since the step-1 baseline. The 28 resolved contests are still `partial` in the queue: the workers only act on them after the step-6 requeue.

Evidence: `docs/verification/dentro-rebuild/evidence/self-run-events-expected-20261207.json` (expected), `self-run-events-blind-20261207.jsonl` (one line per contest), `self_run_events_blind_probe.py` (the probe) and `score_self_run_events.py` (the scoring).

## Requeue and downloads (step 6, 2026-12-07)

The 28 contests that the blind run resolved were `partial` at `organizer_destination_missing` with their three attempts spent. `requeue_self_run_20261207.sh` (in the evidence folder) first wrote each queue row and its generation records to `~/dentro-requeue/dossier-selfrun-20261207T192355.jsonl` on iaia, then, in one transaction, applied the reset that `dossier_queue` uses when it enrolls new authority: a new generation, recorded in `dentro_iaia_dossier_evidence_generation`, with attempts at 0 and state `pending`. The new generation is required, not cosmetic: event receipts are keyed by contest, generation and attempt, so reusing the old generation would collide with its attempt-1 receipts. Earlier generations and their signed daily rows are untouched.

| Stage | Result |
|---|---|
| Events worker | all 28 `event_resolved` on the first attempt, 19:24–19:52 UTC |
| Inventory worker | 24 `complete`, 4 `partial`; 224 files downloaded (185 from `concurso.unimontes.br`, 39 IFMG through the signed S3 redirect), 4 gaps, no listing gaps |
| Approved edital | for all 27 Unimontes contests, the downloaded approved edital has the same SHA-256 as the approved source the contest was opened from |
| Sample re-read | IFMG 374/2025 and Unimontes 06, 07, 22 and 24/2026: all 64 downloaded files re-read from object storage, digest, size and PDF framing verified (`self-run-downloads-sample-20261207.jsonl`, `self_run_downloads_sample.py`) |

**The 4 gaps** are commission portarias that four department pages (editais 01, 06, 17 and 24/2026) link on the university's main site, `unimontes.br`, not on `concurso.unimontes.br`. That server sends only its own certificate, without the intermediate (RNP "ICPEdu GR46 OV TLS CA 2025") that links it to a trusted root; browsers fetch the missing intermediate themselves, Python does not, so each download failed three times with `transport_SSLCertVerificationError`. The downloader keeps certificate verification on; the rows stay gaps until the site serves its full chain or a reviewed intermediate is added to the trust store.

## Steps

1. Move both dossier workers to the current release, measuring first that resolution and inventory outcomes are unchanged for the 84 queued contests.
2. Add the reviewed portal entries (Unimontes, IFMG) and mount the configuration.
3. Implement the `unimontes` reader and its inventory tab, with tests built from saved pages.
4. Implement the `ifmg` reader and its inventory tab.
5. Blind measurement, read-only on iaia: run resolution for the 29 contests; report resolved, pending with reason, and wrong matches separately. Expected: 27 Unimontes and 1 IFMG resolved, UFU pending.
6. Deploy, requeue the 28 with a backup, and check inventory downloads for a sample.

## Not covered

- Banca readers (FGV, Consulplan, Selecon and the other five), which belong with the banca-first plan (`banca-first-discovery.md`).
- The 10 contests at `opening_edital_identity_unsupported` and the other partial reasons.
