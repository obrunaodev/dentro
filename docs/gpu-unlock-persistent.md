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
