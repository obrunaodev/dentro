# Bounded persistent extraction

The extraction worker retains initialized Docling models between jobs and processes eight pages per batch by default. `DENTRO_LAYOUT_BATCH_PAGES` accepts 1–16. Page caches, PDF fingerprints and queue leases retain their existing behavior. Started PDFs receive higher queue priority so they can reach complete extraction before more documents receive only their first batch.

`DENTRO_LAYOUT_PERSISTENT=1` enables in-process conversion in the dedicated worker. Other processes retain the bounded subprocess path. The subprocess redirects model diagnostics to stderr before returning JSON, preventing third-party warnings from corrupting the response.

The optional GPU image is built with `deploy/document-gpu.Dockerfile`, using an existing document image through `DENTRO_DOCUMENT_BASE`. It pins CUDA-enabled PyTorch 2.14.1 and torchvision 0.29.1 for CUDA 12.6. The measured candidate is 8.92 GB total, approximately 6.61 GB above the CPU image.

`deploy/document-gpu.override.yaml` gives only the extraction worker GPU access. Layout and table models use CUDA; Portuguese/English Tesseract OCR continues on CPU. GPU work uses the same FIFO lock as chat and the image worker, checks capacity, and falls back to persistent CPU extraction when admission is unavailable after two seconds. Successful GPU batches move their model weights back to RAM and release cached CUDA memory before releasing admission. Permanently resident GPU weights were rejected because the other workloads need that memory.

The model-offload adapter targets the inspected Docling 2.145.0 layout engine and TableFormer predictor. Changing that dependency requires rechecking these interfaces, resumed conversion, extraction quality and memory release.

`DENTRO_LAYOUT_METRICS=1` writes device, batch size, admission wait and processing duration to worker logs. It has no browser control. GPU visibility and logical device can be configured through `DENTRO_LAYOUT_VISIBLE_DEVICES` and `DENTRO_LAYOUT_DEVICE` in the override.

# Isolated measurements

Both CPU modes used two cores. These samples measure conversion, not crawler throughput or a completion estimate for the entire backlog.

| Sample | Repeated subprocess | Warm persistent CPU |
| --- | --- | --- |
| Four-page edital with four tables | 32.44–32.68 s | 21.46 s |
| One scanned official act | 7.91–9.18 s | 2.81 s |

The extracted Markdown hashes matched between those runs. Repeated CUDA edital conversions also matched the exact CPU text hash and four tables after model offload and restoration.

A combined five-page PDF containing the same edital pages and scanned act took 29.50 seconds on warm CPU and 16.10 seconds of CUDA processing, approximately 1.8 times faster on this sample. Both source text hashes and all four tables matched. CUDA processing peaked at 856.4 MiB allocated; after model offload PyTorch retained 16.8 MiB allocated and 46 MiB reserved. GPU initialization/admission and waiting added 128.10 seconds behind another consumer. Production uses a two-second admission deadline and continues on CPU when GPU access is unavailable.
