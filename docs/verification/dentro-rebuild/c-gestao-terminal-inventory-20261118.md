# Gestão organizer inventory · November 18, 2026

The official Gestão homepage redirects through `/site/` to `/site/site/default.aspx`. The current page shows one static EMATER Edital 01/2026 card in `Em Andamento` and embeds `/site/js/scripts.js`. That script requests the remaining events from `/site/services/Concurso.asmx/GetConcursosEmAndamento` and ends pagination when the response has fewer rows than the requested page size minus the starting index. [Organizer homepage](https://www.gestaodeconcursos.com.br/) · [Organizer application script](https://www.gestaodeconcursos.com.br/site/js/scripts.js)

A read-only first-page POST used page 1, size 10 and index 0. The official response returned HTTP 200 and eight distinct public events. Its first row was the same EMATER Edital 01/2026 event as the static card, with Fundep event 71 and no same-issuer edition sibling. The independent index-1 probe returned the remaining seven in order. This confirms the browser's separate path for expanding the existing first card. [Fundep event](https://fundep.selecao.net.br/informacoes/71/)

The standalone backend verifier checks the scoped homepage receipt, exact pagination control and official script digest before requesting one fixed API page. It rejects full or empty pages, duplicate event codes or URLs, same-issuer edition siblings, mismatched first cards, changed scripts and redirected resource requests. It treats a full first page as incomplete because the API supplied no snapshot identifier to bind multiple pages. The narrow verification covers this organizer section. It leaves the date authorization and the three other pages' dynamic coverage checks pending.

| Retained resource | SHA-256 |
| --- | --- |
| Organizer application script | `a0764281e7e537f51f33fc4d0547fe1f9ec30a29c7bbc98dfed6fc6264faa7a0` |
| First page, index 0 | `ec291beb4997d815721ddd50d4298c7555b090a23e34792e67006bc1bac609e9` |
| First page, index 1 | `5b6037269ce710ceba5d46e95682d5770ed3de54d34bff49adc343a93fa995f0` |

The native root, script and first page replayed to the same proof in the isolated lab under `/private/tmp/dentro-succ-proof-test-secrets-20261118/gestao-paging/adapter`. The suite printed `Ran 44 tests in 4.142s` and `OK`. The exact organizer response stays in the isolated evidence because its unused payload fields are outside the case. [Verifier](../../../rebuild/blind/handoff_asmx.py) · [Regression tests](../../../rebuild/blind/test_handoff_asmx.py)
