# Phase C · INB and UFMG institutional discovery regression

Implemented and tested locally on 2026-11-17 UTC: a separate institution-directory command discovers dated event publications from configured official institution roots. The finite offline replay emits **7 publication candidates**: five INB rows, including the four previously missing records and the second amendment, and two ICB records. Six public PDFs are acquired; the restricted appeal response remains **discovered, listing-only**, with no account request or attachment hash. This is post-blind regression evidence. The sealed acquisition, original score and **Phase C open** decision are unchanged. No browser interface, admission, deployment or continuous scheduler is implemented here.

## What establishes the paths

The original retained INB candidate is metadata, with its excerpt truncated before any outbound address. The retained UFMG body notices concern other editais and link a JavaScript application. Neither input establishes the target ICB department/event path. Consequently this implementation does **not** claim those sealed notices alone recover these six publications. It adds an independently justified, source-scoped institution-directory pass alongside the existing notice handoff.

The configured INB root is qualified by the retained [Gestão official directory](https://www.gov.br/gestao/pt-br/assuntos/gestao/outros/gestao-publica/arquivos-e-publicacoes/dados-ldo/links), which names INB and links its `www.inb.gov.br` host. The UFMG root is qualified by the retained [IEA official university directory](https://iea.agricultura.sp.gov.br/out/BancodeLinks.html), whose UFMG row links `http://www.ufmg.br/`. HTTPS origin normalization follows the existing reader policy. Both qualification bodies and hashes are retained under `authorities` in the [capture manifest](../../../rebuild/blind/fixtures/inb-ufmg-handoff/manifest.json); their URLs and hashes are in the source policy. These are reviewed, configured institution roots, not newly discovered roots from the sealed week.

From those roots, the runtime derives every event path from official links:

- **INB → Trabalhe com a INB → contracted FGV event.** The institution paragraph calls this Concurso Público 2026, names FGV as its contracted organizer and supplies the event link. A same-host 301 changes `/processoseletivo/` to `/concurso/`; each redirect is checked against source authority before requesting the destination. The event page supplies one publication time per CMS paragraph.
- **UFMG → academic-unit directory → ICB → concursos → event folders.** The university directory actually links the ICB homepage. The ICB navigation lists many departments and event folders. Each event's edital identity is learned from its own institutional row, including competing editais. Current-year events receive queue priority; older events remain queued and may still publish current updates. Publication dates alone determine the date window.

The runtime configuration contains source scopes, authority transitions and root qualification, with no named concurso, event identifier, answer-document URL or geographic filter. The ICB host is an explicitly scoped institutional source; unconfigured unit/department hosts remain visible gaps. This is bounded pilot fanout, not university-wide or national completeness.

## Observed publications

| Official publication | Date from its own listing | State |
|---|---|---|
| INB extension communiqué | 2026-11-10 | PDF acquired, 200,553 bytes |
| INB definitive fee-waiver denials | 2026-11-11 | PDF acquired, 916,883 bytes |
| INB definitive fee-waiver approvals | 2026-11-11 | PDF acquired, 2,072,954 bytes |
| INB responses to fee-waiver appeals | 2026-11-11 | Restricted listing retained; account endpoint never requested |
| INB second amendment | 2026-11-11 | PDF acquired, 225,621 bytes; distinct additional row |
| ICB Cronograma, edital 1631/2026, provider record 1700 | 2026-11-10 | PDF acquired, 81,562 bytes |
| ICB written-exam approvals, edital 1631/2026, provider record 1705 | 2026-11-11 | PDF acquired, 169,314 bytes |

Exact URLs, attachment hashes, listing hashes, row text, provider identity, origins and acquisition states are retained in the [machine-readable receipt](evidence/c-inb-ufmg-discovery/receipt.json). `inspection_level=body` means a single PDF's exact bytes are retained; it does not claim content classification. The restricted row has `inspection_level=metadata`, a real listing evidence digest, and `attachment_sha256=null`.

ICB exposes two navigation aliases for each record. The reader merges them only because recognizable **Docman document components** supply the same publisher-native `data-id` on the same HTTPS host and official date. Arbitrary `data-id` attributes and same titles do not establish identity. Both listing paths and download origins survive in `listing_origins`; each ICB publication has one output record. The date comes from that component's explicit `datePublished`, independently of `dateModified`, title/signing dates or sibling rows. A modified-only component cannot donate either its rendered modification date or a signing date in its title as publication evidence. Numeric and Portuguese dates are validated as calendar dates. The FGV CMS's single publication-time field is likewise confined to its own paragraph.

## Reproduce without network or database writes

Use a fresh output directory from the repository root:

```sh
python3 -m rebuild.blind.handoff_directory_week --policy rebuild/blind/handoff_directory_sources.json --replay-capture rebuild/blind/fixtures/inb-ufmg-handoff --output /private/tmp/dentro-inb-ufmg-replay-new --start 2026-11-09 --end 2026-11-15
```

Observed output:

```text
{"roots": 2, "reports": 2, "additional_candidates": 7, "status": "bounded"}
```

The output contains `handoff.json`, `candidates.jsonl` and digest-keyed response bodies. It is separate from sealed week evidence; it does not append, rescore or relabel that evidence. Deterministic captured replay is exercised twice by the regression test.

The final replay accounts for **7 request allowances for INB** and **24 for UFMG**. INB is `incomplete`, with scripts/forms and unsupported edges retained as gaps. UFMG is `bounded`, with a real captured 404 and unvisited older events/unconfigured sources retained explicitly. These are logical replay allowances, not aggregate live acquisition cost. The finite capture retains 30 selected response receipts, two independent authority bodies and one failure; development involved additional bounded inspection/retry attempts.

Each root keeps the existing bounds of 24 request allowances, 90 seconds, 16 MiB reserved bytes, 3 MiB per response and 1,000 considered links. The command accepts at most four independently qualified roots and reports its per-root limits. Depth rises from 5 to **7** to cover university → unit directory → institution → concurso index → event folder → publication detail → file. Unsupported scripts/forms remain unexecuted, and date-less PDFs are not acquired as dated publications. Each failed acquisition preserves its discovered record and error.

Live captures used verified TLS throughout. The existing Python/OpenSSL trust store rejects the ICB server's certificate chain on this workstation. The command now offers an explicit **`--transport system-curl`** option using the installed curl 8.7.1 and its system certificate trust; Python remains the default, with no silent fallback. Public DNS results are validated and pinned using `--resolve`; user curl configuration and proxies are disabled. HTTPS, response bytes, cumulative redirect bodies, headers and time are bounded, and each redirect is authorized before the next request. No `--insecure`, automatic redirects, new package or trust-store change is used.

A separate live ICB-root smoke request through this implemented transport returned **HTTP 200, 133,408 bytes**, SHA-256 `386fd0b14866bddb578e6988390ca10ab8aeb7b957c1481332d7f1eab03b67cc`. The [live receipt](evidence/c-inb-ufmg-discovery/system-curl-smoke.json) links its retained body and preserves an earlier 10-second timeout. The response deadline is now at most 30 seconds per hop, within each root's 90-second budget. Default Python ICB acquisition remains blocked here; the optional system-curl root request is verified locally. This is not a live rerun of the complete benchmark interval or a deployed service.

For an explicitly selected live institution-directory run, omit `--replay-capture` and pass `--transport system-curl`, with a fresh output directory. Such a run makes bounded requests against the two configured institution roots and their derived approved links; results and source failures remain in its output.

## Verification

```sh
python3 -m unittest rebuild.blind.test_handoff_curl rebuild.blind.test_handoff_directory rebuild.blind.test_handoff rebuild.blind.test_handoff_week
python3 -m unittest discover -s rebuild/blind -p 'test_acquire_week.py'
```

Observed output:

```text
Ran 37 tests in 9.073s

OK
Ran 6 tests in 0.001s

OK
```

The new tests cover another synthetic institution/year, prior-year events with current updates, competing events on a shared organizer, restricted dated/undated links without requests, publication versus signing/modification dates, adjacent CMS rows, Portuguese dates, publisher-scoped provider aliases and distinct hosts/protocols/IDs, redirect authorization before requests, loops/hop caps, exact redirected capture replay and all retained official outputs. System-curl tests inspect verified/pinned arguments, reject private DNS and invalid public API inputs before processes, account for redirect bodies and exercise bounded real process output. Existing EMATER and sealed-input regressions still pass. Root configuration preserves the explicitly configured `federal` cohort lane; `source_kind=institution_directory` remains separate, and no vacancy workplace is inferred. No dependencies, service startup, database, GPU, SSH or deployment changes were made.

Strongest alternative considered: special-case known INB/ICB event and file paths. Rejected because those paths would replay the answer instead of deriving them from official institutional evidence. Fetching unrelated retained UFMG editais as though they identified ICB would also misstate provenance; the independent directory pass and its partial scope are explicit.
