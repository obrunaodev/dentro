# A03 pause — 9 November 2026

Stopped before user disconnect. No application deployment. The main worktree at `/Users/bruno/projects/dentro` remains at `7a7fffc` with its pre-existing drafts. During setup the official-canary agent briefly changed that branch reference, then restored it; status and original commit were verified afterward. Do not stage or reset its drafts.

## Saved work

- Isolated integrated replay branch `codex/gazette-reconcile` contains administrator review fencing, API `Cache-Control: no-store`, initialized snapshot/review test fixtures, scoped visibility for blocked multi-index groups, and the original-PDF canary receipt. Its head is the parent of this document commit. It is a prototype and is not approved for deployment.
- The admin guard test suite reported `Ran 42 tests in 55.194s / OK`; deterministic PostgreSQL review-vs-replay test passed. The full 26-test snapshot/review pair has one failure and two errors reproduced on baseline after identical fixture initialization; they remain unresolved.
- `docs/verification/ingestion-v2-a03-group-limits.md` records unresolved >32/incompatible replay groups and an independently reproduced PostgreSQL admission/projection lock inversion. The experimental patch `/tmp/dentro-a03-nonblocking-group-fence.patch` is unsafe and must not be applied as-is. No general deadlock fix was completed.
- `docs/verification/ingestion-v2-a03-official-full-cpu.md` records the 69-page original PDF sweep. Nine pages passed native, 36 more passed OCR, one more passed Qwen with independent OCR corroboration; 23 remain unresolved. The source/act recipe was synthetic; this does not prove final catalog attribution. Qwen 101.55 seconds on one page is not an ETA for the remaining work.
- Real page-22 identity fix and page-level tests remain on coordinator branch (through `fd91d48`). The full-canary test can use the current replay branch, which has the required clean commits and local test additions.

## Service state

The user authorized temporarily stopping BH Maps for the bounded Qwen test. The model test used disposable containers and GPU 0; afterward those containers/network were removed and BH Maps was restored running. A read-only post-check showed `bh-map-qwen-worker` up, GPU process on both GPUs; existing `dentro-model-1` and `cisca-fiscal-model` were stopped as before. No GPU runtime or clock changes. Temporary local PostgreSQL test containers are stopped.

## Still incomplete

A03 is incomplete: 23 official pages need vision or another independently validated recovery; full recovered-edition replay through act attribution, catalog and browser has not been proven. Replay groups above 32 or with incompatible peer contexts remain deferred. The admission-vs-projection lock inversion requires a safe general lock-order/retry design. Verify direct/static historical snapshots and Cloudflare cache cannot bypass replay masking before any deployment; API no-store cannot invalidate copies already cached. Integrate the replay and coordinator branches only after checking test and migration dependencies; never cherry-pick individual replay pieces into production. User requested fixing these gaps before the next phase.
