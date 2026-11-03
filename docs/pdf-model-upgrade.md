# PDF vision upgrade — 3 November 2026

## Deployed configuration

The PDF worker uses `qwen3.8:27b-q4_K_M` through the private inference gateway.
The downloaded manifest SHA-256 is
`25b843619e944cd0ae6069f94ff4e5e26a16e109ccbc0a66a0f05979ed70098e`.
The [official model variant](https://ollama.com/library/qwen3.8:27b-q4_K_M)
contains 17,741,871,917 bytes of layers, including the vision projector.
The existing Ollama 0.40.13 image was reused; no packages, host driver or GPU
settings were installed or changed for this update.

The model is CUDA-visible on GPU 0, with an 8192-token context, four CPU cores
and a 40 GiB container memory limit. The observed running model used about
17.2 GiB of GPU 0 memory. Admission still reserves the shared exclusive lease,
requires at least 45,000 MiB free across the two cards, and checks GPU activity.
Selecting one model GPU does not permit other clients to bypass admission.

The deployed application image and source release are `dentro-runtime:f537eea`
and `/home/iaia/dentro-releases/f537eea`. Apply these Compose files in order:

1. `compose.yaml`
2. `deploy/document-gpu.override.yaml`
3. `deploy/cpu-only.override.yaml`
4. `deploy/pdf-vision.override.yaml`

The model and gateway are running. PDF vision and its CPU preparation, layout
and OCR handoff stages are enabled. BH Maps remains stopped at the user's
request. Source agents, GPU layout workers and the chatbot remain paused.
There is no new browser interface for choosing the model; deployment settings
select it through the environment.

## Comparison results

The same rendered pages, prompts, 8192-token context, 4096-token output limit
and independent OCR checks were used. Durations include loading and validation;
cache state and GPU placement affect these measurements.

| Model | Scanned official act | IT role/salary table | Dense official diary |
| --- | ---: | ---: | --- |
| Qwen3.6 35B-A3B, original | 52.54 s | 24.81 s | Output limit |
| Qwen3.8 27B Q8, candidate | 94.08 s | 126.30 s | 300-second timeout |
| Qwen3.8 27B Q4, selected | 57.53 s | 51.42 s | 173.14 s; rejected by verification |

Both Qwen3.8 variants passed the eleven independently inspected facts on the
scan and table. Q4 also returned the three selected diary facts, for fourteen
reference checks in total. This does not prove complete transcription: the
full diary response had a number absent from both native text and independent
OCR and only 75.1% native unique-word overlap. Its rejection was correct.
A four-region Q4 attempt finished in 260.85 seconds but also failed verification.
That page remains unaccepted; it is not treated as reliable catalog or chat data.

Q4 was selected over Q8 because it passed the same scan/table facts with lower
latency and fits on one card. It is still slower than the original MoE model on
the salary-table sample. The update is not a demonstrated general speedup or
a claim that every PDF is now accurate.

A post-deployment request through the actual gateway completed in 32.16 seconds,
passed all five scanned-act facts, and passed production independent validation.
Ollama reported 100% GPU execution. A later live worker check observed GPU 0 at
98% utilization and 60°C, with an active renewed PostgreSQL job lease. GPU 1
was idle, and no NVIDIA Xid, adapter or bus errors appeared in the boot log.

## Recovery behavior and retained work

The PDF profile sends one request per HTTP batch, including old paired jobs.
It uses a 240-second inference batch budget, 300-second gateway shutdown grace,
and 330-second worker shutdown grace. The gateway joins active request threads
before exiting so their GPU cleanup can finish.

Failed independent verification now escalates to two regions, then four, through
the same bounded retry mechanism as output truncation. A four-region failure is
stored as unaccepted evidence and keeps its original PDF. Acceptance thresholds
were not relaxed. Accepted page checkpoints are preserved across model changes;
explicitly requeued rejected pages can be reconsidered by the new model.

The deployment examined 587 retained rejected vision pages and queued 579 for
model-specific reprocessing at priority zero, behind fresh priority-five work.
Six pages already had pending work; two PDF parser failures were excluded.
New job keys include the manifest revision and page identity. Existing jobs
and accepted text were not reset. This is queued work, not 579 completed fixes.
The live queue initially showed 652 queued jobs and one running job, including
existing work. Older dead-job records remain historical evidence.

Private deployment records, the original environment, queue plan/results and
model reports are under
`/home/iaia/dentro-model-upgrades/20261103T144802Z`. The reprocessing receipt also
remains in `app_data` at `maintenance/model-upgrade-20261103T144802Z`.
The independent Mac evidence directory is
`/Users/bruno/.local/state/dentro/model-upgrades/20261103T144802Z`.

The original host Qwen3.6 weights and private legacy metadata volume remain
untouched. Restoring the previous CPU-only deployment requires stopping PDF
vision, restoring the saved environment and prior Compose files, then restoring
the original CPU-stage configurations. No host reboot or GPU firmware rollback
is needed. That complete deployment rollback was prepared but not exercised.
Fifty-nine other container configurations, images, intentional states and
running process IDs matched the saved inventory, accounting for the requested
BH Maps stop. PostgreSQL and Cisca were not recreated.

## Verification

- OCR/vision responses, regional recovery, admission and metadata: `39` tests
  passed in `115.537s`.
- Model-change eligibility: `1` additional test passed.
- Independent evaluation tooling: `6` tests passed.
- Final Compose configuration and the live production PDF request passed.

These are targeted checks; the entire repository suite was not rerun.
