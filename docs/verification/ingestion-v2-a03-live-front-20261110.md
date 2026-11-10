# A03 local frontend and page 65 checkpoint

10 November 2026. User requested local frontend before A03 work. Existing SSH tunnel listens on `127.0.0.1:18735`; API `/api/health` returned `{"status":"ok","storage":"postgresql"}`. Started the existing frontend using `npm run dev` in `/Users/bruno/projects/dentro/frontend`; `http://127.0.0.1:5179/` returned HTTP 200 and the browser displayed four catalog opportunities. This points to the existing deployed backend, not the isolated A03 changes. No backend deployment occurred and other drafts were untouched.

The original 69-page PDF was replayed in a fresh isolated fixture using cached CPU and recorded model responses. One assembled database has 68 accepted pages; page 65 remains `numeric_evidence_missing` and the edition remains `partial`. The fixture uses synthetic source/act configuration and cannot establish official catalog attribution. See `ingestion-v2-a03-assembled-replay-20261110.md`.

A tested digest-pinned URL continuation proof primitive and separate CPU-only pending recheck were added. The actual page-65 cached worker retained a proof and fresh independent OCR evidence, but deliberately left `accepted=false`; the index remains partial. This does not implement complete fact/act acceptance, because every consumer must bind revalidated PDF and OCR evidence to exact current rows under source/lease fences. See `ingestion-v2-a03-page-65-proof-primitive.md` and `ingestion-v2-a03-page65-pending-proof-20261110.md`.

At integration tree `54cbf08`, the prepared-runtime SQLite/PostgreSQL command `python -m unittest test_ingestion_gazette_reverify test_positional_url_evidence -q` returned:

```text
Ran 147 tests in 102.994s

OK (skipped=1)
```

The one skipped case requires privately mounted original-PDF inputs; a separate supervised CPU test of the actual official PDF is documented in the primitive receipt. The temporary test PostgreSQL was stopped. The proof and pending recheck have not been deployed. A03 remains incomplete until safe proof consumption, actual edition replay, official source/act attribution, production-copy migration and browser validation are proven.
