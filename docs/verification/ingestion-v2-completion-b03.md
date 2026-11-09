# B03 — finite CPU extraction and escalation

Status: verified-existing with three new regression checks. Started 2026-11-09 18:29:16 São Paulo against clean `37c8457`; no production deployment or GPU use. No application logic changed.

`ingestion_page_plan.py` chooses a one-page native preview, remaining native pages in bounded batches, then layout and OCR for unresolved pages, before marking them waiting for agent verification. `ingestion_extraction.py` saves page checkpoints and releases execution slots, while `ingestion_controlled_process.py` delegates child ownership to the independent `ingestion_supervisor.py`. Reopening the repository after a preview now has direct SQLite/PostgreSQL regression coverage, as does processing an independent PDF while another waits for agent verification. A two-page fixture confirms that the processing pipeline reads an IT role after a first page without IT; this is not by itself a catalog-eligibility or browser test.

Existing tests exercise round-robin admissions, waiting without reserving slots, bounded page batches, lease loss, worker SIGKILL, process-group termination, physical exit fencing, exhausted retry budgets and resumed cached pages. Actual layout was run separately in the prepared CPU image with the existing read-only local model volume. These are fixture and process-level checks, not a live deployment or full catalog replay.

Prepared image `dentro-ingestion-v2:test`, isolated PostgreSQL database, test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`:

```text
python -m unittest test_ingestion_extraction test_ingestion_admission_pool -q
Ran 73 tests in 62.884s

OK (skipped=1)
```

The skipped case requires the dedicated CPU Docling image and artifacts; it was run separately with `dentro-ingestion-v2-cpu:test` and `dentro-ingestion-v2-models:/models:ro`:

```text
python -m unittest test_ingestion_extraction.CpuLayoutConsumerTest.test_real_layout_turns_override_inherited_gpu_config_and_obey_two_page_limit -v
Ran 1 test in 18.226s

OK
```

The existing actual native PDF preview test produced `Ran 1 test in 0.140s` / `OK`. The new tests explicitly reopen a repository, rather than restarting the full worker container; separate existing tests kill a worker and exercise supervisor recovery. Qwen was not started, and this does not assess model accuracy. Full source-to-catalog and browser validation remains in later integrated tasks.

Alternative: replace the current scheduler or add GPU workers. Rejected because the existing bounded CPU and supervisor contracts passed the focused tests, and B03 requires no new model/runtime.
