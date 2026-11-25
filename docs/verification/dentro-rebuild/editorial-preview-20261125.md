# Editorial guide on the stable preview

On November 25 the stable preview at port 18129 still served the November 20 catalog bundle. The previous intake rollout changed the crawler workers and the browser API's municipal scope. It left that frontend bundle in place. The browser also received the old SPA HTML when it requested the national coverage JSON.

The replacement web image serves the editorial guide, the searchable territory and power inventory, and the candidate briefs. The browser now receives `index-DA1F0D3t.js` and `index-Bcp_M6wu.css`. The coverage HTTP response is JSON and its bytes match the exported snapshot, SHA-256 `0a53bb6192d713a9eaba207891043ccfa0042b42b836d9036c47d588b8b32967`. This snapshot was measured at 18:22 Brasília time and includes 11,250 applicable scopes. It records Diário acquisition and gaps.

## Browser verification

Four Chromium regression suites passed on the final bundle. They exercised city filters and keyboard operation across breakpoints, distinct openings and scoped role evidence, group expansion and archive navigation, and coverage search, retries and pagination. The mobile-to-desktop filter disclosure failed on the first candidate. Letting the browser own the native toggle between breakpoint changes fixed the failure.

Live Chrome sessions at 1440 and 390 CSS pixels both loaded **Guia de concursos**, switched between confirmed and uncertain matches, opened a concurso brief, and navigated to coverage, the archives and the account page. Neither viewport had horizontal overflow in the tested guide, brief and coverage pages. No uncaught page errors were observed.

- Searching Maceió under Todas as áreas returned one concurso. Its timeline contained the March opening and April amendment once each.
- The CGU brief displayed Auditor Federal de Finanças e Controle and the Ciência de Dados specialty with its official citation. A separate live check of TRF6 displayed Analista Judiciário, Apoio Especializado and Análise de Dados.
- Filtering the coverage table to Maceió showed Executivo with a verified check and Legislativo with its Diário still to identify.
- Salary and registration cutoffs still need current, cited facts per role in the public catalog. Public contest chat and a personal study workspace remain outside this web release. The coverage inventory is a dated export.

## Release isolation

Image `sha256:25bb78b4727bb9ef33867f7e13a9c5d5e6bb9fa1cde8a109273e587710247218` replaced only `dentro-autopreview24-web-1`. Keeping the active Nginx image as the base preserved the existing same-origin API routes and old hashed assets for already-open clients. The new exact-match coverage route returns 404 for a missing file. The health, catalog access, account, uploads and transfer endpoints retained their pre-deploy response statuses. The prior Compose command and container inventories are retained on iaia in `/home/iaia/dentro-editorial-preview.8ZTJgylY`.
