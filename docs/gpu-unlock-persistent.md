# Persistent GPU 0 unlock

The installer uses the same gpu-unlock source revision as the successful
one-GPU trial. It targets PCI function `0000:01:00.0` through the kernel command
line. It does not target GPU 1, replace the NVIDIA driver, change GPU clocks
or power limits, or edit another project's container configuration.

## Installation and activation

`tools/gpu_unlock_persistent.py install RUN --backup BACKUP --target TARGET`
requires root and a verified fresh snapshot. It installs the reviewed module
source through the existing DKMS tooling, copies the verified firmware, builds
and inspects the initramfs, and enables the unlock arguments for future boots.
The current workloads keep running until the separate activation stage.

DKMS is the existing mechanism that rebuilds NVIDIA modules when a kernel is
installed. The unlock module also registers for those rebuilds. This does not
prove compatibility with future kernels or drivers; inspect rebuild results
and retain recovery access during host upgrades. No new APT dependency is
required by this installer.

The build hook skips kernels without a matching unlock module and prints a
warning, allowing older stock kernels to receive boot-image updates. The
installer separately requires the module and firmware in the validated
current kernel's image before enabling activation.

Before activation, preserve the running/stopped service inventory, pause the
active GPU consumers and run a passing stock CUDA benchmark on the target.
`gpu_unlock_persistent.py activate RUN` checks the installation hashes and
baseline, refuses activation while GPU compute processes remain, enables the
observer and reboots. The unlock is then requested on subsequent normal boots.

A permanent DKMS installation was chosen over retaining the trial's separate
kernel-specific image because the trial already proved initial compatibility
and recovery, and DKMS supports module rebuilds during kernel maintenance.

## Recovery

The boot menu remains visible for five seconds. Select **Stock GPU recovery
(unlock disabled)** to boot independent copies of the original kernel and
initramfs without unlock arguments. Those files are under
`/boot/dentro-gpu-stock`; the normal root filesystem is unchanged. This is a
recovery copy of the validated kernel, not a claim about future kernel/driver
compatibility. A hung or unreachable machine still requires local recovery.

To remove the installation, first pause GPU workloads, then run
`gpu_unlock_persistent.py rollback RUN` as root. It verifies the files it owns,
removes its DKMS module and boot configuration, restores the original initramfs
and requests a reboot. If unrelated changes or a kernel upgrade have occurred,
it stops rather than overwrite them; engineering investigation is then needed.
The private snapshot and stability records remain saved.

The rollback implementation supports interrupted installation stages, but a
complete install/remove cycle has not yet been exercised for this persistent
installer. The earlier isolated trial's rollback was verified separately.

## Stability evidence

`dentro-gpu-observer.service` reads both GPUs every 30 seconds and records:

- GPU temperature, fan speed, utilization, power draw/limit and clocks.
- Memory use, performance state and reported clock-limiting reasons.
- New kernel unlock messages, NVIDIA Xid errors and adapter/bus failures.

The RTX 3090 driver reports memory-junction temperature as unavailable; the
logger preserves `N/A` instead of claiming a valid measurement.

Records are in `RUN/stability/metrics.jsonl`, rotated at 5 MiB with four backup
files, bounding the logs to about 25 MiB. The observer runs as the maintenance
user with 128 MiB RAM and a 5% CPU quota. It uses no CUDA workload and changes
no settings. Collection failures are recorded explicitly.

The observer records evidence; it does not classify the machine as stable,
automatically reboot it or send alerts. There is no browser dashboard for
these records. Longer application runs and inspection of these logs are
still required to assess sustained stability.

## Deployment verified — 3 November 2026

The persistent configuration is active on GPU 0. The normal boot command line
contains `gpu_unlock.targets=0000:01:00.0`, the loaded module reports that exact
target, and the kernel reports `gpu_unlock: unlocked`. GPU 1 is not targeted.
Driver 565.77, both GPUs' 1200/5001 MHz clocks and their 370/350 W power limits
remain unchanged.

The fresh stock benchmark measured 49.99/49.98/24.79 TFLOPS for the large
FP16/BF16/TF32 matrix workloads. After persistent activation, those results
were 95.49/95.46/48.23 TFLOPS. The numerical check hashes matched exactly;
the benchmark's peak sampled GPU 0 temperature was 51°C. These are synthetic
results, not measured end-to-end application gains.

All 68 saved container configurations, images and running/stopped states were
restored. BH Maps loaded its pipeline across both GPUs and started generation
30601. Dentro's GPU services and previously stopped training containers remain
stopped. The observer is enabled for boot and running, with no collection
failures or GPU kernel errors during the initial three-minute observation.
That short interval does not prove sustained stability.

The older kernel's build hook initially failed because its unlock module was
absent. The verified hook refresh corrected that case without another reboot;
a direct invocation for kernel 6.9.3 then exited successfully with an explicit
stock-mode warning. All 23 maintenance tests passed.

The private run directory is
`/home/iaia/dentro-gpu-unlock-persistent/20261103T132004Z`; the Mac evidence copy
is `/Users/bruno/.local/state/dentro/gpu-maintenance/20261103T132004Z`.
`activation-verification.json` records the active boot, observer and service
restoration checks. Both directories retain the verified pre-install backup;
the root snapshot also remains at
`/var/backups/dentro-gpu-unlock/20261103T132004Z`.

## Expanding the selection to GPU 1

The installed module already accepts explicit PCI lists. Expansion therefore
uses `tools/gpu_unlock_targets.py` to change only the GRUB selection and the
installation's managed-file receipt. No driver, firmware, module or initramfs
replacement is necessary. This is preferable to reinstalling the module or
using `targets=all`, which would broaden the change beyond the inspected cards.

The change directory is
`/home/iaia/dentro-gpu-unlock-expansion/20261103T140003Z`.
It retains a fresh snapshot and the current container inventory. Its backup
is also copied to the Mac evidence directory with the same timestamp.

1. `gpu_unlock_targets.py stage CHANGE --backup BACKUP --target 0000:06:00.0`
   verifies the current GPU 0 installation and stores the prior selection,
   then prepares `0000:01:00.0,0000:06:00.0` for future normal boots.
2. Pause the originally active GPU consumers and save a passing stock
   benchmark for GPU 1 as `CHANGE/gpu1-baseline.json`.
3. `gpu_unlock_targets.py activate CHANGE` verifies the target configuration,
   requires that GPU 1 baseline and no active GPU compute processes, then
   requests a reboot. Onsite recovery must be available.
4. Verify unlock success and CUDA computation on both cards before restoring
   only the originally running services.

To return to GPU 0 only, pause GPU workloads and run
`gpu_unlock_targets.py revert CHANGE` as root. It verifies and restores the
saved selection and requests a reboot. The existing full-stock recovery menu
entry also remains available if the new boot fails. Reversion to GPU 0 only
has not yet been exercised; the full-stock recovery files remain unchanged.

The 27 target-change and existing maintenance tests pass. GPU 1's stock CUDA
baseline passed with a peak sampled core temperature of 69°C; its 8192-square
FP16/BF16/TF32 results were 49.91/49.97/24.76 TFLOPS. This describes the baseline,
not activation of the second GPU.
