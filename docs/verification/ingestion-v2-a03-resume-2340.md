# A03 resume checkpoint — 9 November 2026

Started 22:48:56 São Paulo; 45-minute deadline 23:33:56. No deployment. Main worktree remains at its original commit with user drafts untouched.

`codex/gazette-reconcile` contains committed local improvements: review-fixture correction (27 SQLite tests passed), lock-contention fix and PostgreSQL tests, context-sensitive numeric OCR verification (90 SQLite/PostgreSQL tests and original page canary), and vision continuation receipt. See `ingestion-v2-a03-admin-review-guard.md`, `ingestion-v2-a03-lock-contention.md`, `ingestion-v2-a03-numeric-context.md`, and `ingestion-v2-a03-vision-resume.md`.

The provisional >32 group replay is isolated on `codex/a03-group-resume`, commits `c521c92` and `cef8ecc`; final focused SQLite/PostgreSQL suite `Ran 61 tests in 96.127s` / `OK`. Do not deploy or merge blindly: malformed or changed archived listing may raise uncaught `ValueError` during peer requalification; migrate and test on a production-shaped copy, and independently verify combined behavior. See `ingestion-v2-a03-large-replay-staging.md` on that branch. Its temporary PostgreSQL was stopped.

Across separate isolated original-PDF canaries 67 of 69 pages have accepted extractions; pages 40 and 65 remain unvalidated. Page 9 was accepted by a CPU recheck of a recorded Qwen response. This is not an assembled full-edition replay or official source-to-catalog verification. The automatic cached-vision recheck draft in `/private/tmp/dentro-vision-numeric-context` is uncommitted and must not be merged: its broad suite has four failures around explicit retries/legacy metadata. BH Maps is restored and running on both GPUs; temporary vision containers/networks removed, Dentro and Cisca models remain stopped. No runtime/clock changes.

External CDN/old static snapshot exposure remains a deployment gate, as do full source-to-catalog/browser replay and production-shaped performance checks. Follow existing A03 scope; do not proceed to another phase or represent the prototype as deployed.
