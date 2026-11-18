# Local preview catalog automation · November 18, 2026

The new preview uses the stable Mac URL [127.0.0.1:18129](http://127.0.0.1:18129/). The local LaunchAgent forwards it to the loopback-only browser service on iaia at port 18133. The earlier browser at port 18131 is available for rollback. Signed delivery uses its own receiver on a separate internal network. Both browser APIs share the existing preview-only application database. An authenticated session opened on the old API returned the same account on its successor before the switch. The existing application schema stayed at version 23.

## Verification

| Check | Observed result |
| --- | --- |
| TypeScript and Vite production build | `tsc --noEmit && vite build` passed with the existing dependency versions. |
| Isolated official publication | Restored the previously reviewed public EMATER evidence and applied iaia schema 103. Reconciliation queued `53c9dbfc057d45919c2f204c7d267ae62dc11fe85164a2ef5968863b599e10cb` as sequence 1. The signed receiver acknowledged it. |
| Browser update | A signed-in Chromium tab went from zero rows to one visible Analista de Sistemas I row with the official banca citation. Its document stayed mounted as the browser fetched the catalog again. |
| Isolated withdrawal | Revoked the exact source route on the disposable copy. Reconciliation queued sequence 2, delivery acknowledged it, and the same tab removed the row. |
| Browser expiry | Replayed the API response at the browser HTTP boundary with a controlled clock. The row disappeared on expiry and stayed hidden when an expired response arrived again. |
| Live routing and delivery | Compared the existing source, its live preview sender copy and the receiver for the complete acknowledged prefix. The one envelope ID, digest and acknowledgment matched. Restart-persistent reconciliation and delivery started with no pending events. The stable URL served the new assets and PostgreSQL readiness. |
| Preview account | Verified `HTTP 401` without a session and `HTTP 200` for the requested test account and authenticated read. The short test credential was provisioned only in the loopback preview database. The normal account password policy was unchanged. |
| Protected services | Existing running container IDs, PIDs, start times and states matched before and after. |

At cutover the real preview returned EMATER role 501 with three vacancies and lifecycle `verification_pending`. Browser reads refresh while the tab is visible and prune rows at the received authority expiry. Candidate selection still requires its own proven lifecycle and availability. The browser rollback restores the old SSH destination, keeping the existing application state, sender and receiver acknowledgment cursor in place. An initial LaunchAgent reload failed before the new route took effect. The script restored the old route, then a retry waited for the old job to unload and verified the new assets.

The stronger alternative to a separate browser shell over the same database was replacing the current preview in place. The sibling release preserved the previous process and eliminated a private-data copy or final-delta race. Stopping catalog workers or restoring a browser route must never rewind either acknowledgment ledger.

## Follow-up worker and source gates

- The integration trial upgraded authority schema 103 to 106. Reapplying it reported `PASS: iaia migrations applied=0 total=106`. The exact signed receipt ledger matched before and after, and all three worker commands ran on the candidate. The same migration then applied on the preview-only iaia source copy. Reconciliation, historical-reference publishing and delivery run under separate bounded workers.
- The successor validation trial exercised signed publication, hold and restoration at sequences 1–3. Astra's review found an unexamined pagination path and a race with a newer observation that had no receipt. Both regressions reject stale successor publication. This trial used a constructed complete successor observation. The retained live EMATER route authority ends November 18, and its actual coverage still needs additional official evidence.
- A standalone [Gestão inventory verification](c-gestao-terminal-inventory-20261118.md) verified eight items and an official terminal first page in `Em Andamento`. It covers one organizer root. The EMATER root and both event pages still need their dynamic coverage verified, together with a newly reviewed window for the live route.
- The [reviewed federal reference worker](c-pilot-reviewed-reference-admission-20261118.md) emitted the retained TRF6 review through its exact historical proof. A two-session test verified the contest fence also used by review enrollment. The authenticated preview has a separate Histórico list. Chromium applied a signed withdrawal while the detail page stayed open, and the next read cleared it without navigation. Playwright verified that an unchanged list refresh preserves keyboard focus and a failed recheck clears the stale list. After cutover, the stable URL returned one reviewed row and zero historical rows in the live preview database.
- The [isolated CGU replay](e1-cgu-runtime-20261118.md) qualified the official directory and exact DOU page, stored the original bytes, checkpointed native evidence, and reproduced the same contest and opening act on repeat. E2 kept the three role scopes pending at the exact-role reader. Workplace and lifecycle still require their own verified decisions before catalog admission.
- A small isolated iaia web check returned HTTP 200 to all 36 reads at six concurrent clients, with an approximate p95 of 95.9 ms. The API, web and PostgreSQL used 88.84 MiB combined in a post-test snapshot. This check used the isolated preview and is narrower than the full 1 GiB target VPS drill.

## Release gates still open

The [seven-scope scheduled crawler](daily-official-catalog-20261118.md) uses its own pilot database. The live preview automatically delivers catalog revisions that pass its reviewed publication rules. The new DOU, ALMG and BH crawl evidence has no corresponding active catalog admission yet. I2 still requires observed fresh-edition and unchanged cycles, or an explicitly identified simulated change. Active role and lifecycle coverage, analysis selection slots, split-host erasure, grounded chat, the 1 GiB VPS release drill and production cutover retain their own acceptance gates.
