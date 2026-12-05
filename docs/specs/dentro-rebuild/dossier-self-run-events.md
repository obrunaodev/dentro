# Dossier events for self-run concursos — plan

**Status:** design approved by Bruno, 2026-12-04 (decisions below). Nothing here is implemented.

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

Until steps 3–4 add the readers, a contest whose issuer has a self-run entry stops at `institution_reader_pending`, without requesting anything from the portal, instead of `organizer_destination_missing`.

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
