# Banca-first discovery — plan

**Status:** proposal for Bruno's approval, 2026-11-27. Nothing here is implemented. It adds a second entry point to discovery; the Diário pipeline stays and keeps its role as the confirming source.

## Why

On 2026-11-27 Dentro showed **0 of 57** independently verified concursos still accepting applications ([national answer key](../../verification/dentro-rebuild/evidence/national-opening-controls-20261127.json), [recall receipt](../../verification/dentro-rebuild/evidence/national-opening-recall-20261127.json)). By coverage-map stage, 30 had no verified Diário route, 11 had a route not yet checked and 16 were missed after a recent check.

Every one of those 57 is run by a banca. Verifiers found 48 of the editais on banca pages, against 2 they could open in a Diário edition. Bancas are a small, slowly changing set (the national seed list has 49) whose sites list every concurso they run, with dates and attachments. Municipal Diários are thousands of publishers, of which 7,219 territory-power scopes still have no verified route.

**Strongest alternative:** keep Diário-first and widen the daily lookback from 1–2 dates to ~45. That would help the 16 checked-but-missed cases and is still worth doing, but it cannot reach the 30 openings whose scope has no verified Diário at all, and route discovery is where the pipeline has been stuck since Nov 25.

## The rule this implements (already agreed)

From the [Nov 25 product interview](../../verification/dentro-rebuild/nationwide-product-audit-20261125.md): *an opening found on the banca before its Diário publication is shown in **A confirmar** with the reason "Aguardando publicação da abertura no Diário Oficial", preserving the órgão-to-banca evidence. When the matching Diário notice is found later, the same record is promoted once, keeping both citations.* This was recorded as an acceptance criterion; no code implements it today (searched `rebuild/` and `frontend/` for the reason text and any awaiting-Diário state).

Today "A confirmar" holds openings whose career or territory match is unresolved. The new reason is a second kind of entry in that same list, with its own label.

## Decision needed from Bruno before building

**What proves that a banca event belongs to the órgão it names?** Options, strongest first:

1. The órgão's official site links to the banca event (the current scout requirement).
2. The edital hosted by the banca names the órgão as issuer and is signed by its authority (prefeito, presidente da Câmara, reitor…).
3. The banca's event page names the órgão.

Recommendation: accept **(1) or (2)** for *A confirmar*. Option 2 is in the document a candidate will read anyway, and the entry stays labelled as awaiting the Diário. Reject (3) alone. Under option 1 only, most of the 57 would still be held, because small municipalities often do not link the event.

## Scope of the first release

- **Platforms first, not bancas.** One reader per hosting platform. The first is `selecao.net.br`, a shared system hosting many bancas on subdomains (Selecon, Itame, Inbraedem, Instituto Nazaré, Assplan, ACCESS, ISET, …). Its event pages are structured. Example: `itame.selecao.net.br/informacoes/40/` shows issuer, edital number and date, registration window with times, status and attachment links. It hosts 24 of the 57 open controls.
- **Then the ten to twelve bancas that recur in the answer key:** FCC, Consulpam, IBGP, Cebraspe, Legalle, Legatus, Quadrix, ICECE, Objetiva, FURB, IDCAP, FGV. Together with `selecao.net.br` they host 40 of the 57.
- Out of scope for this release: Cloudflare-protected or captcha sites (IDECAN's new portal, PCI's PDF links), login areas, and any form submission.

## Pipeline

| Step | What it does | Reuses | New |
|---|---|---|---|
| 1. Banca registry | Add `platform`, `listing_url` and `tenant` to each seed in `rebuild/inventory/national-organizer-seeds.json`; add the bancas found in the answer key. | `inventory/organizers.py` validation | Fields, ~20 new seeds |
| 2. Listing read | Once a day, read each banca's "em andamento / inscrições abertas" listing. Store each event URL, listing digest and time. Stop at a page budget. | `listings/range_http.py` retention and fetch limits | One reader module per platform |
| 3. Event read | For each new or changed event, read issuer, edital number and date, registration window, status, and attachment URLs; download the opening edital into object storage. | Archive storage and hashing from the CIGA/DiOE intake | Platform parser |
| 4. Issuer resolution | Map the issuer text to exactly one institution in the territorial registry (IBGE geography + institution directory). Hold with a reason when zero or several match. | `rebuild/institutions`, `rebuild/geography` | Matching rules plus held-case report |
| 5. Órgão evidence | Apply the rule Bruno chooses above, and record which evidence applied. | `scout_organizer.py` link proof (option 1) | Edital-text check (option 2) |
| 6. Catalog entry | Publish one concurso in *A confirmar* with reason `awaiting_diario_opening`, the banca event and the archived edital as citations. Eligibility filters (permanent posts, no PSS) run on the edital text as today. | Signed delivery to the VPS; the `pending` list that `preference_match` in `catalog/lifecycle_preferences.py` builds for each item | A payload field for the opening's confirmation state, a pending reason derived from it, PT-BR label |
| 7. Promotion | When the Diário pipeline later admits an opening for the same issuer and edital, attach it to the existing record and promote it once. | Existing act identity / alias logic (E1) | Match rule for banca-origin records |
| 8. Daily recheck | Re-read events of non-final concursos daily; a changed attachment creates a new document version on the same concurso. | Daily recheck design (architecture.md) | Banca events added to the schedule |

## Delivery order and acceptance

Each card is small enough to verify on its own. Fixtures come from the answer-key PDFs and pages already retained; expected values stay outside the readers.

1. **B0 — decision.** Bruno picks the órgão-evidence rule.
2. **B1 — `selecao.net.br` reader, offline.** Parse retained listing and event pages from at least five tenants. Acceptance: for each of the 24 answer-key openings hosted there, the parser returns the same issuer, edital number and deadline the verifiers recorded. A suspended or finished event is labelled as such, not as open.
3. **B2 — issuer resolution.** Acceptance: of the 24, every municipal issuer resolves to the right IBGE code. Joint editais (Prefeitura + Câmara, such as Faina and Campo Limpo de Goiás) resolve to both or are held explicitly.
4. **B3 — end to end in the preview.** One tenant, live, on iaia, deployed from a tagged commit. Acceptance: its open concursos appear once in *A confirmar* with the new label and an archived edital that opens with the banca offline; replaying the run creates no duplicates.
5. **B4 — all `selecao.net.br` tenants scheduled daily.** Acceptance: national recall on the answer key, re-measured with `tools/opening_recall.py`, counting both lanes.
6. **B5 — next platforms**, one card per banca, in the order above.
7. **B6 — promotion.** Acceptance: for one opening first seen on a banca, the Diário intake later attaches its notice to the same concurso, which moves out of *awaiting_diario_opening* once.

**Measuring honestly.** The 65-opening answer key was used to pick these bancas, so a high score on it overstates national recall. After B4, freeze a fresh PCI sample with the same rule and a new date, verify it the same way, and report both numbers.

## Risks

- **Banca listings can lag or drop events.** The Diário pipeline remains the confirmation and a second discovery path, so a banca miss is not silent.
- **Issuer names are free text.** A wrong institution is worse than a hold, so step 4 holds on any ambiguity and reports held counts by banca.
- **Platform changes break parsers.** Each reader records its listing digest and parsed count. A sudden drop to zero events is an alert, not a quiet day.
- **Load on small banca sites.** One listing read per banca per day, bounded pages, cached validators, a descriptive User-Agent with no personal data.
- **Deployment.** B3 onward should run from a tagged commit in a fixed directory. Today iaia services run from temporary directories, which makes it unclear which code produced a result.
