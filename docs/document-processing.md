# Bounded persistent extraction

The extraction worker retains initialized Docling models between jobs and processes eight pages per batch by default. `DENTRO_LAYOUT_BATCH_PAGES` accepts 1–16. Page caches, PDF fingerprints and queue leases retain their existing behavior. Started PDFs receive higher queue priority so they can reach complete extraction before more documents receive only their first batch.

`DENTRO_LAYOUT_PERSISTENT=1` enables in-process conversion in the dedicated worker. Other processes retain the bounded subprocess path. The subprocess redirects model diagnostics to stderr before returning JSON, preventing third-party warnings from corrupting the response.

The optional GPU image is built with `deploy/document-gpu.Dockerfile`, using an existing document image through `DENTRO_DOCUMENT_BASE`. It pins CUDA-enabled PyTorch 2.14.1 and torchvision 0.29.1 for CUDA 12.6. The measured candidate is 8.92 GB total, approximately 6.61 GB above the CPU image.

`deploy/document-gpu.override.yaml` gives the two GPU extraction consumers device access. Layout and table models use CUDA; Portuguese/English Tesseract OCR continues on CPU. GPU work coordinates with chat and the image worker, checks capacity, and waits up to ten minutes for FIFO admission before deferring dedicated GPU jobs. Successful GPU batches move their model weights back to RAM and release cached CUDA memory before releasing admission. Permanently resident GPU weights were rejected because the other workloads need that memory.

The model-offload adapter targets the inspected Docling 2.145.0 layout engine and TableFormer predictor. Changing that dependency requires rechecking these interfaces, resumed conversion, extraction quality and memory release.

`DENTRO_LAYOUT_METRICS=1` writes device, batch size, admission wait and processing duration to worker logs. It has no browser control. Each GPU consumer declares CUDA visibility and the physical host index in the override.

# Isolated measurements

Both CPU modes used two cores. These samples measure conversion, not crawler throughput or a completion estimate for the entire backlog.

| Sample | Repeated subprocess | Warm persistent CPU |
| --- | --- | --- |
| Four-page edital with four tables | 32.44–32.68 s | 21.46 s |
| One scanned official act | 7.91–9.18 s | 2.81 s |

The extracted Markdown hashes matched between those runs. Repeated CUDA edital conversions also matched the exact CPU text hash and four tables after model offload and restoration.

A combined five-page PDF containing the same edital pages and scanned act took 29.50 seconds on warm CPU and 16.10 seconds of CUDA processing, approximately 1.8 times faster on this sample. Both source text hashes and all four tables matched. CUDA processing peaked at 856.4 MiB allocated; after model offload PyTorch retained 16.8 MiB allocated and 46 MiB reserved. GPU initialization/admission and waiting added 128.10 seconds behind another consumer. Production uses a two-second admission deadline and continues on CPU when GPU access is unavailable.

# Parallel worker deployment

The GPU override now starts four independent extraction consumers: one pinned to each physical GPU and two CPU-only consumers. Each keeps the same Docling OCR, table, and page-evidence pipeline; CPU consumers do not mark weaker native-only extraction as fully processed. Every consumer uses the PostgreSQL queue's leases, fencing and bounded retries. Each has a three-core ceiling; GPU consumers have 6 GiB RAM each and CPU consumers 4 GiB each. Collection defaults to four concurrent jobs with a four-core ceiling. These are resource ceilings, not reserved cores.

GPU extraction takes a shared lock on the existing global admission file and an exclusive lock for its physical device. Two different GPUs can therefore convert at the same time. Chat and external adapters retain the global exclusive lock and wait for active GPU batches to offload models. New extraction requests cannot pass an earlier queued exclusive request. Existing exclusive consumers remain compatible. CPU extraction continues while GPUs are occupied. Each GPU checks its own free memory (at least 4 GiB) and utilization before conversion; another GPU's extraction does not force it to fall back to CPU.

Identical PDF bytes can arrive from multiple official URLs. A fingerprint lock serializes writes to their shared extraction cache, preventing duplicate conversion and lost page progress across processes. Completed pages remain resumable after process restarts. GPU workers use logical CUDA device 0 inside their individually restricted visibility and declare their physical index separately for host coordination.

Increasing thread count in one process was rejected because Docling conversions are serialized inside that process. Independent consumers permit actual concurrent documents without sharing mutable converter instances. Increasing to more than four extraction consumers requires a measured throughput improvement and enough remaining database and RAM capacity.

A simultaneous four-process benchmark on the production bare metal converted the same two edital pages and one scanned act per process after warming models. GPU 0 took 8.35 seconds, GPU 1 took 8.84 seconds, and the CPU consumers took 14.98 and 14.71 seconds. Both GPU intervals overlapped, and all four processes returned identical edital and scan text hashes and two edital tables each. The batch completed 12 page conversions in about 15 seconds. This demonstrates concurrent conversion and preserved sample output; it is not a forecast of end-to-end catalog completion, which also includes discovery, database reassessment and publication.

Dedicated GPU extraction now uses `DENTRO_LAYOUT_BUSY_POLICY=defer`. If GPU admission is busy, the worker returns the job to the PostgreSQL queue for 30 seconds without spending a failure attempt; it does not silently run Docling on CPU. Explicit CPU workers retain their existing behavior. Collection manifests, HTTP revalidation and immutable public snapshots are described in [collection-integrity.md](collection-integrity.md).
