# Phase two: older records, retries and shared document work

This phase adds recovery to ingestion v2. It does not activate v2 routes, deploy the application, establish live-source coverage, or verify browser behavior. The test tree excludes the pre-existing uncommitted native-cache and aggregation drafts.

## Recovery workflow

The existing container-refresh dispatcher revisits admitted records in bounded batches. For a verified archived page with homologation links but no captured paragraph relationships, it queues one recovery job for the original inspection, reader, policy and route ownership. The job reads the original archive in the existing CPU supervisor. It does not fetch the HTML again. Section-based pages use their original section proof through the existing private section-input mechanism.

Recovery may add adjacent-paragraph evidence and its policy marker. It must preserve the original HTML text, headings and literal links, and the opening-PDF proof. Changed content, an unavailable archive, a stale lease, or changed source authority cannot replace the original verified inspection. A recovered page receives a new inventory signature so its links are examined again.

Previously stopped linked-act previews receive one attempt under the new recovery policy. Refresh visits at most sixteen unresolved attachments per scan, using a persisted cursor; it does not repeatedly restart a finished or dead current-policy job. If an archive was missing or corrupt until a recovery job exhausted its two queue attempts, successful archive resolution allows one separately recorded restoration episode. The original dead job and its attempt count remain stored.

## Durable bounds

Schema 40 adds `ingestion_recovery_allowances` and `ingestion_preview_fetches`. It is additive and does not change source-route activation.

The original `discovery_records.budget` is retained. The recovery allowance stores a snapshot in `original_budget` and reserves work atomically before execution. The record-level allowance permits up to 120 reserved CPU seconds and two document fetches; archived-page turns are individually capped at ten seconds. Each immutable PDF input has a separate 120-second CPU allowance. A confirmed newer resource version can therefore be checked after an older input exhausted its allowance. Returning to the same URL and digest returns to that input's spent history, rather than resetting it. Concurrent reservations cannot exceed these limits.

Ordinary queue retry limits and the existing fair CPU-slot supervisor still apply. Waiting for a publisher cooldown or another worker's download consumes no recovery fetch. Limits remain spent across retries, worker restarts and repeated refreshes. Exhausted recovery leaves the publication unresolved; it cannot justify a finalization or an ownership grant.

Recovery state is currently backend-only. The recovery tables retain accounting, `worker_jobs.last_error` records job failures and exhausted recovery, and `ingestion_container_refresh_gaps` records unavailable archived pages. Attachment failures remain in `ingestion_container_links.reason`. Workers handle the bounded retries automatically. A remaining exhausted or unreadable input requires an engineering correction or an explicit later policy revision, not repeated automatic resets.

## Duplicate work

`ingestion_preview_fetches` coordinates one public-URL acquisition with a 60-second owner lease. Another source path waits or reuses the archived PDF; it still has to pass its own current source and concurso relationship checks. The byte snapshot is reusable for fifteen minutes, subject to archive integrity and the current resource version. Newer known bytes invalidate an older snapshot. A worker that loses its lease cannot publish into this cache.

Complete native pages and layout pages are reused only for the same digest and extraction policy. The original page count and full-page validation remain required. Repeated observations of the same source/resource/unit do not create a second grant, workspace or processing association. Distinct official sources still retain their own authority evidence; sharing public bytes does not transfer permission from one source to another.

## Validation boundaries

Tests use archived official HTTP responses. The private original five-page final-act PDF has SHA-256 `669e3bd764087240bd72355fa3825f49a6d4925fd737f031ed29397f2ec08ad6`; it is not committed. Fast permission and duplicate-path checks reuse retained layout output, while the full replay actually runs CPU extraction on the original PDF and checks the authenticated discovery API.

The broader focused checks reported `Ran 30 tests in 215.882s` / `OK` before the final per-document accounting refinement. The final accounting, cache, concurrency and source-change checks reported `Ran 14 tests in 134.198s` / `OK`. The complete legacy-record/original-PDF replay reported `Ran 2 tests in 175.171s` / `OK`, covering SQLite and PostgreSQL. The additional A→B→A byte-replacement checks, with the original allowances exhausted, reported `Ran 2 tests in 30.034s` / `OK`. The latter checks confirm one active final-act grant and retention of the original spent allowances when previously processed bytes return.

Tests run in isolated SQLite and PostgreSQL 16 environments on the bare metal with two CPU cores and 4 GiB per test container. They reuse the existing model volume and do not use GPUs or restart production services. The staged Python files were compared byte-for-byte against the isolated test snapshot. Relevant cases are in `backend/tests/test_ingestion_phase_two_recovery.py` and `backend/tests/test_ingestion_linked_act_preview.py`; the private-file tests require `DENTRO_TEST_CEFET_ACT` and `DENTRO_TEST_LAYOUT_PAGES`, and actual layout execution additionally requires `DENTRO_TEST_FULL_LAYOUT=1`.

The strongest alternative considered was resetting discovery budgets and restarting all failed jobs. It was rejected because it discards failure history and can repeatedly spend resources on unchanged input. The implementation records a separate, finite recovery allowance and preserves independent source validation.
