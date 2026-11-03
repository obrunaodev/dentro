# Strata 0.2.10 bare-metal benchmark

Tested on 3 November 2026. This was an isolated experiment, not a production
deployment. Dentro continues using Ollama and Qwen3.8-27B Q4_K_M.

## Build and model compatibility

The host has NVIDIA driver 565.77 and two RTX 3090 cards. Strata's published
CUDA packages require newer drivers. The experiment compiled the v0.2.10
source with CUDA 12.6.3 for architecture 86 instead of changing the host driver.
The engine reports version 0.1.56. Both GPU and CPU image encoders compiled.

The build used NVIDIA's registry because Docker Hub timed out:
`nvcr.io/nvidia/cuda:12.6.3-devel-ubuntu24.04`, digest
`sha256:392c0df7b577ecae17a17f6ba7f2009c217bb4422f8431c053ae9af61a8c148a`.
That development image is 7,352,791,188 bytes. Python wheels occupied about
55 MiB. Dependencies, including CMake 4.4.3 and Ninja 1.13.2, stayed inside
containers. Compilation used two jobs, four CPU cores and an 8 GiB memory cap.

The retained Ollama Qwen3.6 model was rejected before GPU execution:

```text
strata-q36: blk.0.ssm_alpha.weight is Q4_K, expected F32, BF16, F16 or Q8_0
```

The deployed dense Qwen3.8-27B model declares architecture `qwen35`, while the
built engine reports `qwen4exp qwen35moe`. Neither existing file was a usable
drop-in candidate. Rather than patching Strata's tensor loader, the test used
its supported Unsloth files at revision
`5bc3e238d916f48a861bac2f8a1990a0e9b7e98d`:

| File | Bytes | Verified SHA-256 |
| --- | ---: | --- |
| Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf | 22,853,663,008 | `55983c5a75a1ab969824077b3bb3de4146e82a9234072b48ad4e8f92ad3fe9f1` |
| mmproj-F16.gguf | 899,283,584 | `71f3cbc1f7cc0f30d09d41cfa924c0060827ebc33bf15ace7e86661e856f0160` |

Independent streaming SHA-256 checks passed for both complete files. Tokenizer
export from the supported model reported `round trip: 16 strings, 0 failed`.

## Execution and results

The candidate used GPU 0 through CDI, the existing shared exclusive GPU lease,
four CPU cores and a 40 GiB container memory cap. Its API had an independent
key, an internal Docker network, no published port and no production database
credentials. Model settings were context 8192, output limit 4096, temperature
zero, reasoning disabled, MTP drafts 2 and prefill 512. GPU image encoding used
up to 2048 image tokens. Both model and encoder executed on GPU 0.

The existing PDF fixtures, rendered-page prompts, reference facts and production
OCR verification were reused without changing acceptance thresholds. Requests
used the OpenAI-compatible API. Strata lacked its optional `jsonschema`
package; Dentro still checked the returned JSON fields and independently
validated the transcription. No additional package was installed for that.

| Case | Warm elapsed time | Result |
| --- | ---: | --- |
| Scanned official act | 15.51 s | All 5 reference facts; production validation accepted |
| IT role and salary table | 25.45 s | All 6 reference facts; production validation accepted |
| Difficult diary, whole page | 80.68 s | Output limit; HTTP 502 `structured_output_failed`; no accepted transcription |
| Same diary, four regions | 119.55 s | All 3 reference facts; production validation rejected: `vision_not_independently_verified` |

The four regions completed in 10.86, 40.50, 39.76 and 14.40 seconds, followed
by whole-page independent verification. Finding selected facts does not prove
complete or accurate transcription. The rejected diary text was not published
or inserted into production storage.

These are single-run warm-model observations, excluding initial model loading.
They are not an engine-only comparison: weights, quantization, MTP and image
encoding differ from the Ollama configurations in
[the earlier benchmark](pdf-model-upgrade.md). In particular, the original
Ollama Qwen3.6 table result was 24.81 seconds, so this Strata result does not
establish a general speed advantage over that model. The current Qwen3.8 Q4
table result was 51.42 seconds in its earlier evaluation.

GPU usage reached 100%, with approximately 23,527 MiB allocated on GPU 0.
Observed core temperature during requests was approximately 51–52°C. GPU 1
remained idle. The container reached its full 40 GiB memory limit, including
charged file cache; memory events reported `oom 0` and `oom_kill 0`. No NVIDIA
Xid or kernel hardware-error entry was found during the check. This short run
does not establish long-term stability.

## Build anomaly and restoration

One CUDA compile failed with `identifier "fmoat" is undefined`, although the
referenced header contained `float`. Its SHA-256 matched the clean base image.
Retrying the same source succeeded without a patch. The cause is unresolved;
the experiment did not establish whether this was a compiler or hardware issue.

The first admission attempt used the SSH account and failed on the queue file's
permissions before model execution. Its cleanup restored the three Dentro GPU
services. Subsequent tests used admission from the container, matching normal
application access, without changing host permissions.

The candidate stopped with exit code 0 and `OOMKilled=false`. Its lease was
released and Ollama resumed loading production work. Verification checked all
71 original containers: no Config, HostConfig or Image changes, no running-state
changes, and no unexpected PID changes. Only Dentro's vision worker, inference
gateway and model server were intentionally restarted. Cisca retained its PID;
BH Maps retained its stopped state. GPU settings remained 1200 MHz graphics,
5001 MHz memory, and 370 W / 350 W power limits.

The experiment therefore remains undeployed. Faster successful examples did
not resolve the difficult diary failure. VRAM allocation was about 23 GiB,
versus about 17 GiB for the current model, and the candidate reached its
40 GiB container memory cap including file cache.

## Retained evidence

Server artifacts are under `/home/iaia/dentro-strata-test`: pinned source,
custom Dockerfile, compiled binaries, verified weights, evaluation scripts,
build logs and result receipts. The benchmark used the isolated build-stage
image `f489656cd188` with those binaries mounted; a production runtime image
was not packaged. The stopped `dentro-strata-build-resume` container retains
the completed build tree. Private configuration and inventory files include
credentials and must not be printed or committed.

Results are `results/strata-pdf-results.json` and
`results/strata-regions-results.json`. Verification receipts are
`model-verification.json` and `restoration-verification.json`. Test containers
have no automatic restart policy. Restoring service required no host driver,
toolkit, Docker daemon, boot, clock or power configuration changes.
