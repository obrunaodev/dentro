# Phase C · Dynamic notice handoff regression

Implemented and tested locally on 2026-11-17 UTC: a standalone acquisition command connects retained Diário notice evidence to an official institution/event list and its public attachments. It appends unlabelled discovery candidates to a new week output. It has no browser interface, catalog admission, continuous scheduler or deployment. The sealed blind acquisition and its score remain unchanged.

## Observed result

Offline replay finds **three additional dated attachment candidates** from the previously missed EMATER notice: the preliminary registration, special-condition and reserved-vacancy lists, each listed by the official institution on **2026-11-10**. It acquires the special-condition PDF, **87,512 bytes**, SHA-256 `3fcd7803952788bec8607c7408419e31f45abe7d1e2e1ad59953b55a37b905f6`. Registration and reserved-vacancy file transfers exceeded the existing **3 MiB** response cap on one live attempt each; both remain discovered with `download_status=bounded` and no attachment-body hash. Overall outcome: **bounded**.

The notice is retained MG page 39 in `pages/mg-2026-11-10.pdf.json`, exact text offsets **11278–11614**, with page-file digest `d6fe411407bd296c3a73b7cd72993929271987972b71fe3ef83875ab8c19fc13` and original API-body digest `70b9119cfae3c42c704e47e47d39bbe2ac57ef2bc0e0c76734b7e3e39fb44435`. The command obtains the unambiguous printed `www.emater.mg.gov.br` from that span. The separately captured [official root](https://www.emater.mg.gov.br/) links a **Concurso Público 001/2026** page; the reader selects it by the notice's normalized edital number/year rather than a stored event ID. The [derived official event page](https://www.emater.mg.gov.br/portal.do?flagweb=novosite_concurso_publico&grupo=1193) supplies each individual title, date and download link in its own `files-horizontal` HTML row. Date inheritance is limited to that document's intermediary chain, never a page header.

The original notice also prints the organizer domain across interleaved PDF columns. That broken address is not reconstructed by guessing. This regression follows the institution's independently sufficient public list; it does not demonstrate an organizer reader. Cross-host órgão→banca→file traversal is covered by synthetic boundary tests only. A historical institution route absent from the finite offline capture, a JavaScript navigation link, and unexecuted page scripts remain explicit gaps. The two over-cap transfers are retained as failures rather than substituted with known answer files. **Phase C remains open; the frozen nine-miss measurement is unchanged.**

## Reproduce without network or database writes

From the repository root, use a fresh output directory:

```sh
python3 -m rebuild.blind.handoff_week --acquisition docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition --policy rebuild/blind/handoff_sources.json --replay-capture rebuild/blind/fixtures/emater-handoff --output /private/tmp/dentro-handoff-replay-new --start 2026-11-09 --end 2026-11-15
```

Observed output:

```text
{"notices": 1, "additional_candidates": 3, "deferred_notices": 0, "status": "bounded", "statuses": ["bounded"]}
```

The new output contains `handoff.json`, digest-keyed bodies, and `candidates.jsonl` with the original **1,946** rows preserved byte-for-byte plus **3** new rows. Each new row preserves the notice's `lane` and `source_id`. Listing-only rows have `inspection_level=metadata`, `evidence_sha256` equal to the real official listing digest, and `attachment_sha256=null`; the one acquired PDF has `inspection_level=body` and its actual file hash. `notice_locator`, `origins`, listing rows, parent edges and response receipts retain the provenance. Separate intermediary attachments keep separate hashes without inventing an aggregate document hash.

The [official regression capture](../../../rebuild/blind/fixtures/emater-handoff/manifest.json) contains three retained response bodies and two recorded cap failures. The [machine-readable regression receipt](evidence/c-handoff-discovery/receipt.json) records the replay; neither is part of the sealed blind input. These are post-blind regression results, not a new blind measurement or proof that all nine earlier misses are fixed.

## Scope and checks

The generic implementation uses source-level HTTPS origin/path scopes and explicit cross-source authority edges. Its supplied pilot configuration covers only the MG Diário, EMATER and Gestão sources. It does not configure named concursos, document IDs, expected labels or expected-answer URLs. Same-host paths outside approved scopes, unapproved cross-host transitions, changed/redirected receipts and private-address connections cannot silently establish evidence. Existing public-address-pinned HTTPS transport is reused; all redirects remain unsupported.

Static HTML readers support explicit date rows in lists, tables, paragraphs, articles and recognized document divs, generic captions, intermediary pages, next/numbered pagination, URL deduplication, content deduplication and separate source origins. Fixed run budgets cap 12 notices, 24 request allowances, 90 network seconds and 16 MiB of conservatively reserved bytes; each response is at most 3 MiB. Depth is 5 and each notice examines at most 1,000 links. Deferred work and partial failures remain in the receipt. The input adapter supports retained page text and retained body excerpts with an explicit nearest edital/concurso context; other forms are reported as unsupported rather than negative coverage.

Unsupported protocols include public JSON APIs, form submissions, arbitrary JavaScript, browser rendering and general PDF column reconstruction. Scripts/forms/embedded controls leave a dynamic-coverage gap even when static links succeed. Application extraction, publication eligibility and catalog admission are later stages. No running service, database, GPU configuration or sealed benchmark evidence was changed.

```sh
python3 -m unittest rebuild.blind.test_handoff rebuild.blind.test_handoff_week
python3 -m unittest discover -s rebuild/blind -p 'test_acquire_week.py'
```

The first command exercises cross-host and path trust, event identity, source/date provenance, generic captions, row-date isolation, pagination/loops/limits, oversized and unavailable attachments, duplicate URLs/content, multi-file intermediaries, later recovery, compatible output, deterministic replay and rejected input tampering. The existing acquisition tests remain separate.

Observed test output:

```text
Ran 24 tests in 2.472s

OK
Ran 6 tests in 0.001s

OK
```

Strongest alternative considered: pin the known event and attachment URLs in a special EMATER recipe. Rejected because a successful answer-key replay would not demonstrate notice-driven event discovery. A general browser crawler would cover more dynamic sites, but it has no qualified runtime here; unsupported dynamic behavior stays visible instead of implying production coverage.
