# GPU unlock trial — 3 November 2026

The isolated test boot reported a successful unlock of GPU 0, and the short
CUDA benchmarks showed increased throughput with unchanged numerical check
outputs. This is evidence for these workloads, not a production deployment
or a long-term stability result.

## Environment

- Selected device: RTX 3090, PCI `0000:01:00.0`; GPU 1 was not targeted.
- Source commit: `7eb51bccae0a0b7e599e084d971170e9a1e82d0c`.
- Kernel: `6.12.10-76061203-generic`; installed NVIDIA driver: `565.77`.
- PyTorch `2.5.1+cu121`, CUDA `12.1`, using the same existing image for both runs.
- Graphics clock: 1200 MHz; memory clock: 5001 MHz; GPU 0 power limit: 370 W.
- GPU 1 retained its 1200/5001 MHz clocks and 350 W power limit.
- Three warmups and ten timed repetitions per workload; median CUDA-event time.
- The isolated container had two CPU cores, 4 GiB RAM and no network or queue access.

No driver or package was installed. The firmware artifacts used by the module
were extracted separately; they did not replace the installed driver.

## Measurements

| Workload | Stock | Unlocked | Throughput ratio |
| --- | ---: | ---: | ---: |
| FP16 matrix, 8192 square | 49.93 TFLOPS | 94.85 TFLOPS | 1.900× |
| BF16 matrix, 8192 square | 49.92 TFLOPS | 95.36 TFLOPS | 1.910× |
| TF32 matrix, 8192 square | 24.78 TFLOPS | 48.10 TFLOPS | 1.941× |
| BF16 attention, sequence 1024 | 0.1454 ms | 0.1208 ms | 1.204× |

The 4096-square matrix tests showed ratios between 1.891× and 1.915×.
The sampled GPU 0 temperature peaked at 48°C during the stock run and 50°C
during the unlocked run. Clocks and power limits matched between runs.
Actual power consumption was not recorded.

The FP16, BF16 and TF32 correctness checks used 256-square matrices, compared
against CPU double precision with a 1% relative-error limit. Their output
hashes were bit-identical between stock and unlocked runs. The larger timed
workloads passed finite-output checks; they did not receive full elementwise
comparisons. No BH Maps, OCR or LLM end-to-end speedup was measured.

The kernel reported `gpu_unlock: unlocked` for the selected PCI function.
The inspected test-boot log contained no NVIDIA Xid, adapter-initialization or
GPU-fallen-off-bus messages. This does not establish hardware health under
sustained load. Loading the unsigned out-of-tree module marked the test kernel
as tainted, as expected; it was not a signed stock-kernel component.

## Recovery verification

The temporary boot entry and initramfs were removed. After the normal reboot,
the command line contained no unlock options and the unlock module was absent.
Both GPUs returned to their saved clock and power-limit settings.

A third CUDA run passed the same numerical checks with bit-identical hashes.
The restored 8192-square FP16/BF16/TF32 results were 49.81, 49.90 and
24.70 TFLOPS, respectively: within 0.3% of the original stock results.
This verifies that the measured matrix-throughput increase did not remain
after rollback; a physical power cycle was not required for this recovery.
The restored attention time was 0.1695 ms, slower than the original 0.1454 ms.
Its short timing sample is more variable, so it is weaker evidence of an
application benefit than the large matrix measurements.

BH Maps was restored only after that verification. All 68 saved containers
matched their original configuration, image and running/stopped state.
Dentro GPU services and the originally stopped training containers remained
stopped. The restoration receipt is `service-restoration.json` in the private
evidence directories.

The restored BH Maps application loaded its pipeline across `cuda:0` and
`cuda:1`, reported readiness and started processing generation 30521.
Its existing monitoring-export authentication error was also present in logs
from before the trial; no monitoring configuration was changed.

The first rollback attempt stopped before changing files because its guard
misinterpreted GRUB's consumed `next_entry=` as another scheduled boot.
Commit `5bb42da` corrects that check and adds regression tests; all 13 helper
tests passed before the successful retry.

## Evidence and tradeoff

The private run directory on the server is
`/home/iaia/dentro-gpu-unlock-test/20261103T123800Z`.
The Mac evidence directory is
`/Users/bruno/.local/state/dentro/gpu-maintenance/20261103T123800Z`.
The verified boot/configuration backup remains on both machines. Private
container inventories and configuration archives are not committed.

A permanent DKMS installation would make future activation automatic.
The separate one-time boot was chosen to preserve the normal boot image and
prove both the benefit and the recovery process before considering permanence.
