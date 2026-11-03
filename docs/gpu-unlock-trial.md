# Isolated GPU unlock trial

This procedure prepares a temporary boot of the pinned gpu-unlock module.
It does not establish compatibility or a performance improvement until the
actual CUDA benchmarks and return to normal boot have completed.

## Preconditions

- Someone must be available at the machine to recover a failed boot.
- Save the original boot files, GPU settings and all container states with
  `tools/gpu_unlock_snapshot.py`, and verify an independent copy on the Mac.
- Build and inspect the module and firmware before running the boot helper.
- Preserve the original GPU clocks and power limits throughout the comparison.
- Use a separate initramfs and one explicit PCI function; never select `all`.

The helpers are restricted to the inspected legacy-GRUB RTX 3090 host.
They are not a general installer or a replacement for the stock driver.

## Prepare and measure

1. Run `gpu_unlock_boot.py prepare RUN --backup BACKUP --target PCI_FUNCTION`
   as root in the operator's SSH terminal. `RUN`, `BACKUP` and `PCI_FUNCTION`
   must be the verified maintenance directory, snapshot and chosen device.
   Preparation leaves the normal kernel/initramfs intact and does not reboot.
2. Inspect the generated execution order, hashes and GRUB configuration.
   Stop only the originally running GPU consumers and record that action.
   Keep intentionally stopped training and Dentro GPU services stopped.
3. Run `gpu_unlock_benchmark.py` in an existing, pinned CUDA image exposing
   only the selected GPU, with no network, application credentials or queues.
   Save its output as `RUN/baseline.json`; require successful CUDA computation.
4. Run `gpu_unlock_boot.py boot-test RUN` as root. It checks the baseline and
   absence of GPU compute processes, selects the test for one boot and reboots.
5. After SSH returns, inspect the boot arguments, module logs and both GPUs.
   Confirm that only the intended PCI function was targeted and that clocks
   and power limits did not change. Repeat the same benchmark with
   `--baseline RUN/baseline.json` and a separate output file.

The benchmark compares numerical hashes as well as elapsed time.
A short synthetic run cannot establish long-term stability or application
speedup. An unsuccessful numerical comparison disqualifies the trial.

## Return to normal boot

Run `gpu_unlock_boot.py rollback RUN` as root from the operator's SSH terminal.
It verifies the saved hashes, removes only its test menu and test initramfs,
and reboots when currently using the test entry. It retains the backups.

If SSH does not return, use the local keyboard and screen to select the normal
first GRUB entry, not **Dentro GPU unlock test (one GPU only)**. The test entry
is selected once through `next_entry`; the normal default remains entry zero.
A hang still requires a local reset or power cycle; the helper cannot recover
an unreachable machine remotely. If GPU register changes persist after a warm
reboot, fully power off and restart before measuring the normal state again.

Verify the normal command line, absence of the unlock module, GPU settings and
CUDA results before restoring originally running GPU services. Compare every
container's running/stopped state and restart policy against the inventory.
Process IDs naturally change across a reboot; they are not a restoration test.

## Why not install through DKMS?

A persistent DKMS installation is the strongest alternative for ongoing use.
The separate initramfs is preferable for this trial because it leaves the
normal boot image and system module directories untouched and limits the test
selection to one boot. It does not eliminate the possibility of a failed boot.
