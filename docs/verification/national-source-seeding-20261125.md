# Nationwide source seeding on iaia

## Production snapshot

On November 25, 2026, PostgreSQL contained an existing source record or a pending discovery request for each of the 11,250 applicable scopes, for both Diário and órgão. Repeating nationwide enrollment inserted zero jobs. There were zero duplicate scope/kind requests.

A scope is a geography paired with a power or independent-institution category. A registered state or federal category can contain many institutions. These counts measure routes into those categories. They do not enumerate every employer, historical issue, organizer or concurso.

| Diário status | Before, 18:22 BRT | After, 19:07 BRT |
| --- | ---: | ---: |
| Recent check backed by evidence | 108 | 494 |
| Scheduled and awaiting evidence | 183 | 2,216 |
| Registered and awaiting scheduling | 2,317 | 6 |
| Diário still to identify | 8,642 | 8,534 |

The browser showed 414 checked at 19:02. The stable preview served 494 in its 19:07 coverage export. The publisher reads live PostgreSQL every 15 minutes and replaces the file atomically. The public status uses the current or previous Brasília calendar day and can fall when evidence ages. A verified check may cover only part of the publication record. [Coverage page](http://localhost:18129/?cobertura=1)

## What the discovery worker received

- For all 5,569 ordinary municipal jurisdictions, the registry has a direct institutional candidate for at least one power. There are direct candidates for 5,412 Executivos and 5,166 Legislativos. The other 157 Executivos and 403 Legislativos have a starting point through the other power’s candidate. Acceptance still requires an actual referral and the correct issuer.
- Across the 11,250 scopes, the production census found 2,716 Diários and 317 órgãos with route history. It found pending discovery for the other 8,534 Diários and 10,933 órgãos. This is distinct from the recent daily-check count above.
- The municipal seed inventory includes 1,036 archive nominations across 944 municipalities from Querido Diário. A third-party nomination gives the worker somewhere to look. The worker verifies the issuer’s own portal, dated listing and original document before registering the Diário. [Directory](https://api.queridodiario.org.br/cities)
- A batch enrolled 2,314 previously qualified municipal routes in staggered daily checks. The Espírito Santo shared publisher supplied evidence for 106 scopes across 67 municipalities. The unattended check for Câmara de Aracruz found a concurso amendment. This run established retrieval; signed delivery for this publisher was outside the verified result. [DOM/ES](https://ioes.dio.es.gov.br/dom)
- The Amazonas Tribunal de Contas supplied 144 municipal portal nominations. Live issuer checks corroborated 111 URLs across 90 powers. The other 33 remain leads. The state and federal batch supplied 225 nominations and recorded 64 verified URLs across 54 scopes. [TCE-AM](https://www.tceam.tc.br/?page_id=88739)
- The Paraíba executive Diário had been misread because the first decree was signed one day before the edition. The repaired reader verified the November 24 original and queued 26 candidate pages; replay added zero duplicate jobs. The Pernambuco legislative Diário completed its scheduled check and found one candidate page.

One held case was Guarantã do Norte (MT). The official November 25 edition 1.109 identifies the municipality and date. Its cover alone does not establish which power issued it. The public map therefore received no branch-specific credit from that PDF. [Official municipal archive](https://diariooficial.guarantadonorte.mt.gov.br/edicoes/)

The alternative was to credit a successful shared publisher to every affiliated municipality and power. This would assign coverage to issuers absent from the edition. Shared readers instead require issuer-specific evidence before updating that scope.

## Reproduction

1. Run `python -Bm rebuild.listings.national_demand` in the discovery runtime to count seedable pairs without contacting a source.
2. Run it with `--enqueue` twice. The second pass must return an empty `new_requests` object. Use `rebuild.listings.national_registry_batch.batch(connection, scopes())` to cross-check the actual database rather than inferring queue coverage from the inventory.
3. Compare the source recheck receipts against the live coverage export. Retired portals, a different tenant on a shared host, missing dated originals and incomplete editions remain unresolved.
4. The final discovery candidate test ran on an isolated PostgreSQL 16 database. Result: `Ran 34 tests in 1.192s`, `OK`. The stable role processed real scopes after release with two bounded workers. The role had zero restarts at the check.

## Public counts by UF

Federal scopes are listed under União. State-level and municipal scopes are grouped by UF.

| UF | Applicable | Recent check | Scheduled | Registered | Diário to identify |
| --- | ---: | ---: | ---: | ---: | ---: |
| AC | 48 | 1 | 0 | 0 | 47 |
| AL | 208 | 23 | 58 | 0 | 127 |
| AM | 128 | 23 | 95 | 0 | 10 |
| AP | 36 | 0 | 0 | 0 | 36 |
| BA | 838 | 0 | 0 | 0 | 838 |
| CE | 372 | 16 | 67 | 0 | 289 |
| DF | 4 | 0 | 0 | 1 | 3 |
| ES | 160 | 10 | 96 | 0 | 54 |
| GO | 496 | 28 | 98 | 0 | 370 |
| MA | 438 | 0 | 0 | 2 | 436 |
| MG | 1,710 | 74 | 386 | 0 | 1,250 |
| MS | 162 | 35 | 1 | 0 | 126 |
| MT | 288 | 32 | 95 | 0 | 161 |
| PA | 292 | 26 | 110 | 0 | 156 |
| PB | 450 | 15 | 92 | 0 | 343 |
| PE | 372 | 31 | 144 | 0 | 197 |
| PI | 452 | 1 | 0 | 0 | 451 |
| PR | 802 | 32 | 128 | 0 | 642 |
| RJ | 188 | 1 | 4 | 0 | 183 |
| RN | 338 | 21 | 116 | 0 | 201 |
| RO | 108 | 13 | 29 | 0 | 66 |
| RR | 34 | 7 | 12 | 0 | 15 |
| RS | 998 | 28 | 212 | 0 | 758 |
| SC | 594 | 76 | 468 | 1 | 49 |
| SE | 154 | 0 | 0 | 0 | 154 |
| SP | 1,294 | 0 | 1 | 2 | 1,291 |
| TO | 282 | 1 | 0 | 0 | 281 |
| União | 4 | 0 | 4 | 0 | 0 |
