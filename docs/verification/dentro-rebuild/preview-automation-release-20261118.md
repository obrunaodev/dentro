# Local preview catalog automation · November 18, 2026

The new preview uses the stable Mac URL [127.0.0.1:18129](http://127.0.0.1:18129/). The local LaunchAgent forwards it to the new loopback-only web service on iaia at port 18131. The previous preview remains on its own remote port. The new API shares the existing preview-only application database and uses a separate, internal transfer network. Account sessions and preferences have one database authority. An authenticated session opened on the old API returned the same account on the new API before the switch. The existing application schema stayed at version 23.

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

## Release gates still open

The [seven-scope scheduled crawler](daily-official-catalog-20261118.md) uses its own pilot database. The live preview automatically delivers catalog revisions that pass its reviewed publication rules. The new DOU, ALMG and BH crawl evidence has no corresponding active catalog admission yet. A second scheduled overnight cycle is required by I2. Active role and lifecycle coverage, analysis selection slots, split-host erasure, grounded chat, the 1 GiB VPS release drill and production cutover retain their own acceptance gates.
